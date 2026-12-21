"""Unit tests for validators, storage providers, extractors, OCR, preprocessing, and chunking."""

import hashlib
import io
import zipfile
from pathlib import Path
from unittest.mock import patch

import httpx
import pymupdf
import pytest
from docx import Document as DocxDocument

from backend.documind.core.exceptions import (
    BadRequestError,
    PayloadTooLargeError,
)
from backend.documind.documents.chunker import chunk_pages
from backend.documind.documents.extractors import (
    DocxExtractor,
    ExtractedPage,
    PdfExtractor,
    TxtExtractor,
)
from backend.documind.documents.ocr import (
    DisabledVisionOCRProvider,
    TesseractOCRProvider,
)
from backend.documind.documents.preprocessor import preprocess_text
from backend.documind.documents.validators import (
    sanitize_filename,
    validate_document_upload,
)
from backend.documind.storage import LocalFileStorage, SupabaseStorage


def _make_pdf_bytes(page_texts: list[str]) -> bytes:
    doc = pymupdf.open()
    for text in page_texts:
        page = doc.new_page()
        if text:
            page.insert_text((72, 72), text)
    data = doc.tobytes()
    doc.close()
    return data


def _make_docx_bytes(paragraph: str, table_cell: str) -> bytes:
    doc = DocxDocument()
    doc.add_paragraph(paragraph)
    table = doc.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text = "Key"
    table.rows[0].cells[1].text = table_cell
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_validator_sanitizes_and_checks_magic_bytes_and_size():
    assert sanitize_filename("../../etc/passwd.pdf") == "passwd.pdf"
    assert sanitize_filename(r"C:\secret\report.pdf") == "report.pdf"

    pdf_bytes = _make_pdf_bytes(["Hello valid PDF document with plenty of text."])
    validated = validate_document_upload(
        filename="../../my report.pdf",
        data=pdf_bytes,
        max_file_size_bytes=1024 * 1024,
    )
    assert validated.original_filename == "my report.pdf"
    assert validated.content_type == "application/pdf"
    assert validated.sha256_hash == hashlib.sha256(pdf_bytes).hexdigest()

    # Fake PDF rejected
    with pytest.raises(BadRequestError, match="PDF signature"):
        validate_document_upload(
            filename="fake.pdf",
            data=b"not a real pdf",
            max_file_size_bytes=1024 * 1024,
        )

    # Arbitrary ZIP disguised as DOCX rejected
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w") as zf:
        zf.writestr("evil.txt", "hello")
    with pytest.raises(BadRequestError, match="DOCX document structure"):
        validate_document_upload(
            filename="fake.docx",
            data=zip_buf.getvalue(),
            max_file_size_bytes=1024 * 1024,
        )

    # Binary TXT rejected
    with pytest.raises(BadRequestError, match="binary data"):
        validate_document_upload(
            filename="bin.txt",
            data=b"hello\x00world",
            max_file_size_bytes=1024 * 1024,
        )

    # Oversize rejected
    with pytest.raises(PayloadTooLargeError):
        validate_document_upload(
            filename="big.txt",
            data=b"a" * 200,
            max_file_size_bytes=100,
        )


def test_local_storage_roundtrip_and_traversal_guard(tmp_path: Path):
    storage = LocalFileStorage(tmp_path / "uploads")
    key = "users/u1/documents/d1/original.pdf"
    storage.upload(storage_key=key, data=b"pdf-bytes", content_type="application/pdf")
    assert storage.exists(storage_key=key) is True
    assert storage.download(storage_key=key) == b"pdf-bytes"
    assert storage.delete(storage_key=key) is True
    assert storage.exists(storage_key=key) is False

    with pytest.raises(BadRequestError):
        storage.upload(storage_key="../escape.pdf", data=b"x", content_type="application/pdf")


def test_supabase_storage_uses_private_service_role_auth():
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        if request.method == "POST":
            return httpx.Response(200, json={"Key": "bucket/users/1/file.pdf"})
        if request.method == "GET":
            return httpx.Response(200, content=b"cloud-bytes")
        if request.method == "HEAD":
            return httpx.Response(200)
        if request.method == "DELETE":
            return httpx.Response(200)
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    storage = SupabaseStorage(
        supabase_url="https://demo.supabase.co",
        service_role_key="srv-secret-key",
        bucket="documind-documents",
        client=client,
    )
    key = "users/u1/documents/d1/original.pdf"
    storage.upload(storage_key=key, data=b"cloud-bytes", content_type="application/pdf")
    assert storage.exists(storage_key=key) is True
    assert storage.download(storage_key=key) == b"cloud-bytes"
    assert storage.delete(storage_key=key) is True
    client.close()

    assert len(captured) == 4
    assert captured[0].headers["authorization"] == "Bearer srv-secret-key"
    assert captured[0].headers["x-upsert"] == "false"
    assert "/storage/v1/object/documind-documents/" in str(captured[0].url)


def test_extractors_pdf_docx_txt_and_real_ml_book():
    # Digital + empty scanned PDF page
    pdf_bytes = _make_pdf_bytes(
        ["This is a digital page with more than thirty characters of text.", ""]
    )
    pages = PdfExtractor(min_text_chars_per_page=30).extract(pdf_bytes)
    assert len(pages) == 2
    assert pages[0].needs_ocr is False
    assert pages[1].needs_ocr is True

    # DOCX paragraphs + tables
    docx_bytes = _make_docx_bytes("Neural Networks Overview", "Gradient Descent")
    docx_pages = DocxExtractor().extract(docx_bytes)
    assert "Neural Networks Overview" in docx_pages[0].text
    assert "Gradient Descent" in docx_pages[0].text

    # TXT cp1252 fallback
    txt_pages = TxtExtractor().extract("Café ML notes".encode("cp1252"))
    assert "Café ML notes" in txt_pages[0].text

    # Real read-only extraction verification on repository ML_Book.pdf
    ml_book = Path("data/raw_docs/ML_Book.pdf")
    if ml_book.is_file():
        before_hash = hashlib.sha256(ml_book.read_bytes()).hexdigest()
        raw_bytes = ml_book.read_bytes()
        book_pages = PdfExtractor(min_text_chars_per_page=30).extract(raw_bytes)
        assert len(book_pages) > 10
        assert sum(len(p.text) for p in book_pages) > 1000
        assert hashlib.sha256(ml_book.read_bytes()).hexdigest() == before_hash


def test_ocr_applies_limit_only_to_eligible_pages_and_vision_is_disabled():
    # 20 digital pages + 18 OCR-eligible pages -> only first 15 OCR pages run!
    pages = [
        ExtractedPage(page_number=i + 1, text="Digital content " * 5, needs_ocr=False)
        for i in range(20)
    ] + [
        ExtractedPage(page_number=21 + i, text="", needs_ocr=True)
        for i in range(18)
    ]
    dummy_pdf = _make_pdf_bytes(["x"] * 38)
    provider = TesseractOCRProvider(languages="eng+hin", dpi=180)

    with (
        patch.object(TesseractOCRProvider, "is_available", return_value=True),
        patch.object(
            TesseractOCRProvider,
            "_ocr_single_page",
            side_effect=lambda _doc, page_num: f"OCR text page {page_num}",
        ),
    ):
        summary = provider.apply_ocr(
            pdf_bytes=dummy_pdf,
            pages=pages,
            max_ocr_pages=15,
            truncate_on_limit=True,
        )

    assert summary.ocr_pages_eligible == 18
    assert summary.ocr_pages_processed == 15
    assert summary.ocr_pages_skipped == 3
    assert summary.ocr_truncated is True
    assert pages[20].ocr_applied is True
    assert pages[34].ocr_applied is True
    assert pages[35].ocr_applied is False  # skipped beyond 15 OCR pages

    # Disabled vision OCR must refuse implicit execution
    with pytest.raises(BadRequestError, match="disabled by default"):
        DisabledVisionOCRProvider().apply_ocr(
            pdf_bytes=dummy_pdf,
            pages=pages,
            max_ocr_pages=15,
        )


def test_preprocessor_and_token_aware_chunking_preserve_devanagari_and_pages():
    cleaned = preprocess_text("ma-\nchine   learning\r\n\r\n\r\nमशीन लर्निंग\x00 notes")
    assert "machine learning" in cleaned
    assert "मशीन लर्निंग" in cleaned
    assert "\x00" not in cleaned

    pages = [
        ExtractedPage(page_number=3, text="Gradient descent optimizes loss. " * 25),
        ExtractedPage(page_number=4, text="Random forests combine decision trees. " * 15),
    ]
    chunks = chunk_pages(
        pages,
        chunk_size_tokens=60,
        chunk_overlap_tokens=15,
        model_name="gpt-4o-mini",
    )
    assert len(chunks) >= 3
    assert all(c.token_count <= 60 for c in chunks)
    assert {c.page_number for c in chunks} == {3, 4}
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))
