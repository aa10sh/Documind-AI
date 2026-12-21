"""Legacy vs. v2 parity verification on data/raw_docs/ML_Book.pdf (read-only, zero API cost)."""

import hashlib
import importlib.util
import time
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest
from langchain_core.messages import BaseMessage

from backend.documind.ai.providers.embedding_provider import EmbeddingProvider
from backend.documind.ai.providers.llm_provider import LLMProvider
from backend.documind.core.config import Settings
from backend.documind.core.constants import AppEnvironment
from backend.documind.db.base import Base
from backend.documind.db.repositories.auth_repo import AuthRepository
from backend.documind.db.session import create_db_engine, create_session_factory
from backend.documind.documents.chunker import chunk_pages
from backend.documind.documents.extractors import PdfExtractor
from backend.documind.documents.preprocessor import preprocess_pages
from backend.documind.services.chat_service import ChatService
from backend.documind.services.document_service import DocumentService
from backend.documind.services.summary_service import SummaryService
from backend.documind.services.thread_service import ThreadService
from backend.documind.storage import LocalFileStorage

ML_BOOK_PATH = Path("data/raw_docs/ML_Book.pdf")

KEY_ML_TERMS = (
    "machine learning",
    "linear regression",
    "decision tree",
    "classification",
    "backpropagation",
    "neural network",
    "supervised",
)


class _ParityMockLLM(LLMProvider):
    @property
    def model_name(self) -> str:
        return "gpt-4o-mini"

    @property
    def max_output_tokens(self) -> int:
        return 600

    def generate(
        self,
        messages: Sequence[BaseMessage],
        *,
        max_output_tokens: int | None = None,
    ) -> str:
        prompt = "\n".join(str(m.content) for m in messages)
        if "Combine the following section summaries" in prompt:
            return (
                "Summary of ML_Book.pdf covering machine learning fundamentals, "
                "regression, classification, and ensemble methods."
            )
        if "section" in prompt.lower():
            return "Section covers core machine learning algorithms and evaluation."
        return "Machine learning learns patterns from data [ML_Book.pdf, p. 1]."

    def stream(
        self,
        messages: Sequence[BaseMessage],
        *,
        max_output_tokens: int | None = None,
    ) -> Iterator[str]:
        yield self.generate(messages, max_output_tokens=max_output_tokens)


class _ParityMockEmbedder(EmbeddingProvider):
    @property
    def model_name(self) -> str:
        return "text-embedding-3-small"

    @property
    def dimensions(self) -> int:
        return 1536

    def _vec(self, text: str) -> list[float]:
        vec = [0.0] * 1536
        low = text.lower()
        vec[0] = float(low.count("machine learning") + 1)
        vec[1] = float(low.count("regression") + 0.1)
        vec[2] = float(low.count("decision tree") + 0.1)
        # Unit-normalize for clean cosine similarity
        norm = sum(x * x for x in vec) ** 0.5
        return [x / norm for x in vec]

    def embed_query(self, text: str) -> list[float]:
        return self._vec(text)

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]


@pytest.mark.skipif(not ML_BOOK_PATH.is_file(), reason="data/raw_docs/ML_Book.pdf missing")
def test_v2_ml_book_extraction_chunking_and_rag_parity(tmp_path: Path):
    # Verify original PDF stays strictly read-only
    sha_before = hashlib.sha256(ML_BOOK_PATH.read_bytes()).hexdigest()
    raw_bytes = ML_BOOK_PATH.read_bytes()

    # --- v2 extraction, preprocessing & token-aware chunking ---
    t1 = time.perf_counter()
    v2_pages = PdfExtractor(min_text_chars_per_page=30).extract(raw_bytes)
    v2_extract_s = time.perf_counter() - t1
    preprocess_pages(v2_pages)
    v2_chunks = chunk_pages(v2_pages, chunk_size_tokens=400, chunk_overlap_tokens=80)
    v2_text = "\n".join(p.text for p in v2_pages)

    # Ensure zero mutation of original file
    sha_after = hashlib.sha256(ML_BOOK_PATH.read_bytes()).hexdigest()
    assert sha_after == sha_before

    # Coverage, metadata & performance sanity checks
    assert len(v2_pages) > 0
    assert len(v2_text) > 10_000
    assert len(v2_chunks) > 0
    assert all(c.page_number is not None and 1 <= c.page_number <= len(v2_pages) for c in v2_chunks)
    assert all(c.token_count <= 400 for c in v2_chunks)
    assert v2_extract_s >= 0

    v2_low = v2_text.lower()
    for term in KEY_ML_TERMS:
        assert term in v2_low, f"v2 extraction missed expected ML term: {term}"

    # --- Full v2 end-to-end ingestion, summary caching, Q&A, citation & 2,000-token cap ---
    db_file = tmp_path / "parity.db"
    storage_dir = tmp_path / "storage"
    settings = Settings(
        app_env=AppEnvironment.TEST,
        _env_file=None,
        database_url=f"sqlite:///{db_file.as_posix()}",
        local_storage_dir=storage_dir,
        enable_ocr=False,
        min_similarity_score=0.2,
    )
    engine = create_db_engine(settings)
    Base.metadata.create_all(engine)
    SessionLocal = create_session_factory(engine)
    llm = _ParityMockLLM()
    embedder = _ParityMockEmbedder()
    storage = LocalFileStorage(storage_dir)

    try:
        with SessionLocal() as db:
            user = AuthRepository(db).create_user(email="parity@example.com", password_hash="h")
            db.commit()

            doc_svc = DocumentService(db, settings, storage, embed_fn=embedder.embed_documents)
            uploaded = doc_svc.upload_document(
                user_id=user.id,
                filename="ML_Book.pdf",
                data=raw_bytes,
            ).document
            processed = doc_svc.claim_and_process(uploaded.id, user.id)
            assert processed.chunk_count == len(v2_chunks)

            # Summarization (map-reduce + cache)
            sum_svc = SummaryService(db, settings, llm)
            s1 = sum_svc.summarize_document(document_id=processed.id, user_id=user.id)
            s2 = sum_svc.summarize_document(document_id=processed.id, user_id=user.id)
            assert s1.cached is False and "machine learning" in s1.summary.lower()
            assert s2.cached is True

            # Grounded Q&A with verifiable page citation & hard 2,000-token cap
            thread = ThreadService(db, settings).create_thread(user_id=user.id, title="Parity")
            chat_svc = ChatService(
                db=db,
                settings=settings,
                llm=llm,
                embedding_provider=embedder,
            )
            turn = chat_svc.run_turn(
                thread_id=thread.id,
                user_id=user.id,
                question="What is machine learning and regression?",
                client_request_id="parity-q1",
            )
            assert turn.total_input_tokens <= 2000
            assert len(turn.citations) >= 1
            assert all(c["filename"] == "ML_Book.pdf" for c in turn.citations)
            assert all(1 <= c["page_number"] <= len(v2_pages) for c in turn.citations)
    finally:
        engine.dispose()


@pytest.mark.skipif(not ML_BOOK_PATH.is_file(), reason="data/raw_docs/ML_Book.pdf missing")
@pytest.mark.skipif(
    importlib.util.find_spec("pypdf") is None,
    reason=(
        "pypdf is a legacy-only dependency not installed in the v2 environment "
        "(backend/requirements-v2.txt uses PyMuPDF)."
    ),
)
def test_legacy_pypdf_side_by_side_comparison():
    from pypdf import PdfReader

    from backend.utils.chunking import split_text_into_chunks

    sha_before = hashlib.sha256(ML_BOOK_PATH.read_bytes()).hexdigest()
    raw_bytes = ML_BOOK_PATH.read_bytes()

    reader = PdfReader(str(ML_BOOK_PATH))
    legacy_text = "\n".join((page.extract_text() or "") for page in reader.pages)
    legacy_chunks = split_text_into_chunks(legacy_text)

    v2_pages = PdfExtractor(min_text_chars_per_page=30).extract(raw_bytes)
    preprocess_pages(v2_pages)
    v2_chunks = chunk_pages(v2_pages, chunk_size_tokens=400, chunk_overlap_tokens=80)
    v2_text = "\n".join(p.text for p in v2_pages)

    assert hashlib.sha256(ML_BOOK_PATH.read_bytes()).hexdigest() == sha_before
    assert len(v2_pages) == len(reader.pages)
    assert len(v2_chunks) > 0 and len(legacy_chunks) > 0
    assert len(v2_text) >= int(len(legacy_text) * 0.80)

    legacy_low = legacy_text.lower()
    v2_low = v2_text.lower()
    for term in KEY_ML_TERMS:
        if term in legacy_low:
            assert term in v2_low, f"v2 missed key term present in legacy extraction: {term}"
