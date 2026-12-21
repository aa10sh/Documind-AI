"""Strict upload validation: filename sanitization, extension, magic-byte MIME, size, SHA-256."""

import hashlib
import io
import re
import zipfile
from dataclasses import dataclass
from pathlib import PurePath

from backend.documind.core.constants import ALLOWED_DOCUMENT_EXTENSIONS
from backend.documind.core.exceptions import BadRequestError, PayloadTooLargeError

_UNSAFE_FILENAME_CHARS_RE = re.compile(r"[^\w.\- ()\u0900-\u097F]+")

_CANONICAL_CONTENT_TYPES: dict[str, str] = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain; charset=utf-8",
}


@dataclass(frozen=True)
class ValidatedUpload:
    """Result of validating an uploaded file before persisting to storage/DB."""

    original_filename: str
    extension: str
    content_type: str
    size_bytes: int
    sha256_hash: str
    data: bytes


def sanitize_filename(raw_filename: str | None) -> str:
    """Strip directory traversal, control chars, and invalid characters safely."""
    if not raw_filename:
        raise BadRequestError("Uploaded file must have a valid filename.")
    # Handle both POSIX and Windows separators defensively.
    basename = raw_filename.replace("\\", "/").split("/")[-1].strip()
    basename = basename.replace("\x00", "")
    basename = _UNSAFE_FILENAME_CHARS_RE.sub("_", basename).strip(" .")
    if not basename:
        raise BadRequestError("Uploaded file must have a valid filename.")
    if len(basename) > 200:
        stem = PurePath(basename).stem[:180]
        suffix = PurePath(basename).suffix[:20]
        basename = f"{stem}{suffix}"
    return basename


def _verify_pdf_signature(data: bytes) -> None:
    if not data.startswith(b"%PDF-"):
        raise BadRequestError("File content does not match a valid PDF signature.")


def _verify_docx_signature(data: bytes) -> None:
    if not (data.startswith((b"PK\x03\x04", b"PK\x05\x06"))):
        raise BadRequestError("File content does not match a valid DOCX archive.")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if "word/document.xml" not in archive.namelist():
                raise BadRequestError(
                    "Uploaded archive is missing required DOCX document structure."
                )
    except zipfile.BadZipFile as exc:
        raise BadRequestError("Uploaded DOCX file is corrupted or invalid.") from exc


def _verify_txt_signature(data: bytes) -> None:
    if b"\x00" in data[:4096]:
        raise BadRequestError("Uploaded TXT file appears to contain binary data.")


def compute_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def validate_document_upload(
    *,
    filename: str | None,
    data: bytes,
    max_file_size_bytes: int,
    declared_content_type: str | None = None,
) -> ValidatedUpload:
    """Validate extension, byte-size, magic-byte signature, and compute SHA-256."""
    safe_name = sanitize_filename(filename)
    extension = PurePath(safe_name).suffix.lower()

    if extension not in ALLOWED_DOCUMENT_EXTENSIONS:
        allowed = ", ".join(sorted(ALLOWED_DOCUMENT_EXTENSIONS))
        raise BadRequestError(
            f"Unsupported file type '{extension or 'unknown'}'. Allowed: {allowed}."
        )

    size_bytes = len(data)
    if size_bytes == 0:
        raise BadRequestError("Uploaded file is empty.")
    if size_bytes > max_file_size_bytes:
        max_mb = max_file_size_bytes / (1024 * 1024)
        raise PayloadTooLargeError(
            f"File exceeds the maximum allowed size of {max_mb:.0f} MB."
        )

    if extension == ".pdf":
        _verify_pdf_signature(data)
    elif extension == ".docx":
        _verify_docx_signature(data)
    elif extension == ".txt":
        _verify_txt_signature(data)

    return ValidatedUpload(
        original_filename=safe_name,
        extension=extension,
        content_type=_CANONICAL_CONTENT_TYPES[extension],
        size_bytes=size_bytes,
        sha256_hash=compute_sha256(data),
        data=data,
    )
