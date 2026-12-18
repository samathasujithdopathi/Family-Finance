import os
import uuid
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.core.exceptions import ValidationError

ALLOWED_RECEIPT_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg"}
MAX_UPLOAD_BYTES = 2 * 1024 * 1024

_MAGIC_SIGNATURES = {
    ".pdf": (b"%PDF-",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
}


def validate_receipt_upload(uploaded_file) -> str:
    """Validate receipt upload extension, size, and file magic bytes."""
    if uploaded_file.size > MAX_UPLOAD_BYTES:
        raise ValidationError("Receipt file must not exceed 2 MB.")
    ext = os.path.splitext(uploaded_file.name or "")[1].lower()
    if ext not in ALLOWED_RECEIPT_EXTENSIONS:
        raise ValidationError("Allowed receipt types: PDF, PNG, JPG, JPEG.")

    pos = uploaded_file.tell()
    header = uploaded_file.read(16)
    uploaded_file.seek(pos)
    signatures = _MAGIC_SIGNATURES[ext]
    if not any(header.startswith(sig) for sig in signatures):
        raise ValidationError(
            "Uploaded file content does not match the declared file type."
        )
    return ext


def store_private_receipt(*, household_id: int, uploaded_file) -> str:
    """Store validated upload outside public static roots with a random filename."""
    ext = validate_receipt_upload(uploaded_file)
    base_root = Path(
        getattr(settings, "PRIVATE_UPLOAD_ROOT", settings.BASE_DIR / "private_uploads")
    )
    target_dir = base_root / f"household_{household_id}"
    target_dir.mkdir(parents=True, exist_ok=True)
    safe_name = f"{uuid.uuid4().hex}{ext}"
    dest = target_dir / safe_name
    with dest.open("wb") as fh:
        for chunk in uploaded_file.chunks():
            fh.write(chunk)
    return f"household_{household_id}/{safe_name}"


def resolve_private_upload_path(relative_path: str) -> Path | None:
    """Safely resolve a stored private receipt path preventing traversal."""
    if not relative_path:
        return None
    base_root = Path(
        getattr(settings, "PRIVATE_UPLOAD_ROOT", settings.BASE_DIR / "private_uploads")
    ).resolve()
    candidate = (base_root / relative_path).resolve()
    if base_root not in candidate.parents or not candidate.is_file():
        return None
    return candidate


def delete_unreferenced_receipt(*, household_id: int, relative_path: str) -> bool:
    """
    Delete an obsolete private receipt file ONLY if no ExpenseEntry references it.

    Intended to run inside transaction.on_commit after a successful replacement so
    validation rollbacks and historically referenced receipts are never deleted.
    """
    normalized = (relative_path or "").strip()
    if not normalized or not normalized.startswith(f"household_{household_id}/"):
        return False

    ExpenseEntry = apps.get_model("expenses", "ExpenseEntry")
    if ExpenseEntry.objects.filter(receipt_file_path=normalized).exists():
        return False

    resolved = resolve_private_upload_path(normalized)
    if resolved is None:
        return False
    try:
        resolved.unlink(missing_ok=True)
        return True
    except OSError:
        return False
