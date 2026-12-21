"""Unit tests for Module 5 AI core (100% mocked — zero OpenAI API calls)."""

import uuid
from collections.abc import Sequence
from unittest.mock import patch

import pytest
from langchain_core.messages import BaseMessage
from openai import APIConnectionError

from backend.documind.ai.memory.context_budget import (
    HistoryMessage,
    assemble_rag_context,
    format_chunk_header,
)
from backend.documind.ai.memory.summarizer import ConversationSummarizer
from backend.documind.ai.memory.token_counter import count_chat_messages_tokens
from backend.documind.ai.prompts import load_prompt
from backend.documind.ai.providers.embedding_provider import (
    EmbeddingProvider,
    OpenAIEmbeddingProvider,
)
from backend.documind.ai.providers.llm_provider import LLMProvider, OpenAILLMProvider
from backend.documind.ai.rag.evaluator import GroundingEvaluator
from backend.documind.ai.rag.generator import (
    INSUFFICIENT_EVIDENCE_MESSAGE,
    RAGGenerator,
    build_citations,
)
from backend.documind.ai.rag.language_detector import detect_language
from backend.documind.ai.rag.query_processor import normalize_query
from backend.documind.ai.rag.query_rewriter import QueryRewriter
from backend.documind.ai.rag.retriever import RAGRetriever
from backend.documind.ai.rag.translator import Translator
from backend.documind.core.config import Settings
from backend.documind.core.constants import AppEnvironment, LanguageCode, LanguageMode
from backend.documind.core.exceptions import BadRequestError, ExternalServiceError
from backend.documind.db.repositories.vector_base import (
    RetrievedChunk,
    VectorStoreRepository,
)


class _FakeLLM(LLMProvider):
    def __init__(self, responses: list[str] | None = None, *, error: Exception | None = None):
        self.responses = list(responses or ["Mocked grounded answer [ML_Book.pdf, p. 4]."])
        self.error = error
        self.calls: list[tuple[list[BaseMessage], int | None]] = []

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
        self.calls.append((list(messages), max_output_tokens))
        if self.error is not None:
            raise self.error
        return self.responses.pop(0) if self.responses else "fallback"


class _FakeEmbedder(EmbeddingProvider):
    def __init__(self, dims: int = 1536):
        self._dims = dims
        self.queries: list[str] = []

    @property
    def model_name(self) -> str:
        return "text-embedding-3-small"

    @property
    def dimensions(self) -> int:
        return self._dims

    def embed_query(self, text: str) -> list[float]:
        self.queries.append(text)
        vec = [0.0] * self._dims
        vec[0] = 1.0
        return vec

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [self.embed_query(t) for t in texts]


def _make_settings(**overrides) -> Settings:
    data = {
        "app_env": AppEnvironment.TEST,
        "_env_file": None,
        "openai_api_key": "sk-test-only",
        "openai_chat_model": "gpt-4o-mini",
        "openai_embedding_model": "text-embedding-3-small",
        "openai_embedding_dimensions": 1536,
        "max_input_tokens": 2000,
        "max_output_tokens": 600,
    }
    data.update(overrides)
    return Settings(**data)


def _chunk(
    text: str,
    *,
    filename: str = "ML_Book.pdf",
    page: int | None = 4,
    idx: int = 0,
    score: float = 0.88,
) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        filename=filename,
        chunk_index=idx,
        page_number=page,
        content=text,
        token_count=len(text.split()),
        score=score,
    )


def test_all_nine_prompt_files_load_and_reject_traversal():
    expected = [
        "system_rag",
        "rag_qa",
        "query_rewrite",
        "conversation_summary",
        "translate_hi_to_en",
        "translate_en_to_hi",
        "doc_summary_map",
        "doc_summary_reduce",
        "eval_grounding",
    ]
    for name in expected:
        content = load_prompt(name)
        assert len(content) > 40

    with pytest.raises(FileNotFoundError):
        load_prompt("../config")


def test_openai_provider_configuration_and_output_cap_fields():
    settings = _make_settings()
    llm_provider = OpenAILLMProvider(settings)
    assert llm_provider.model_name == "gpt-4o-mini"
    assert llm_provider.max_output_tokens == 600

    client = llm_provider._build_client(600)
    assert client.model_name == "gpt-4o-mini"
    assert client.max_tokens == 600

    emb_provider = OpenAIEmbeddingProvider(settings)
    assert emb_provider.model_name == "text-embedding-3-small"
    assert emb_provider.dimensions == 1536
    assert emb_provider._client.dimensions == 1536

    # Provider failure translates safely into ExternalServiceError
    with (
        patch.object(
            OpenAILLMProvider,
            "_build_client",
            side_effect=APIConnectionError(request=None),  # type: ignore[arg-type]
        ),
        pytest.raises(ExternalServiceError),
    ):
        llm_provider.generate([])


def test_hard_2000_token_input_budget_truncation_priority_and_reallocation():
    # Oversized chunks (> 950 tokens combined), long history, and long summary
    long_sentence = "Gradient descent iteratively updates model parameters to minimize loss. "
    heavy_chunks = [
        _chunk(long_sentence * 35, filename="ML_Book.pdf", page=1, idx=0, score=0.95),
        _chunk(long_sentence * 35, filename="ML_Book.pdf", page=2, idx=1, score=0.90),
        _chunk(long_sentence * 35, filename="Notes.pdf", page=5, idx=2, score=0.80),
        _chunk(long_sentence * 35, filename="Notes.pdf", page=6, idx=3, score=0.70),
    ]
    heavy_history = [
        HistoryMessage(role="user" if i % 2 == 0 else "assistant", content=f"Turn {i}. " + long_sentence * 4)
        for i in range(16)
    ]
    heavy_summary = "Prior summary sentence. " * 60

    assembled = assemble_rag_context(
        question="How does gradient descent minimize loss?",
        chunks=heavy_chunks,
        history=heavy_history,
        rolling_summary=heavy_summary,
        max_input_tokens=2000,
        chunk_budget_cap=950,
        max_chunk_reallocation_tokens=300,
        history_budget_cap=450,
        summary_budget_cap=250,
    )

    recounted = count_chat_messages_tokens(assembled.messages, model_name="gpt-4o-mini")
    assert recounted == assembled.total_input_tokens
    assert assembled.total_input_tokens <= 2000
    assert assembled.truncated is True
    # Highest-scored chunk header MUST survive truncation
    joined_content = "\n".join(str(m.content) for m in assembled.messages)
    assert format_chunk_header(heavy_chunks[0]) in joined_content
    assert "How does gradient descent minimize loss?" in joined_content

    # Headroom reallocation when no history or summary exists (still strictly <= 2000)
    no_hist = assemble_rag_context(
        question="Explain gradient descent.",
        chunks=heavy_chunks,
        history=[],
        rolling_summary="",
        max_input_tokens=2000,
        chunk_budget_cap=950,
        max_chunk_reallocation_tokens=300,
    )
    assert no_hist.total_input_tokens <= 2000
    assert no_hist.breakdown["chunks_tokens"] > assembled.breakdown["chunks_tokens"]

    # Query + system alone exceeding budget raises BadRequestError cleanly
    with pytest.raises(BadRequestError, match="exceed the maximum input budget"):
        assemble_rag_context(
            question="word " * 2200,
            chunks=[],
            max_input_tokens=2000,
        )


def test_language_detection_translation_and_fallback():
    assert normalize_query("  Hello\x00   world  ") == "Hello world"
    assert detect_language("What is Logistic Regression?") == LanguageCode.ENGLISH
    assert detect_language("मशीन लर्निंग क्या है?") == LanguageCode.HINDI
    assert detect_language("Linear regression kya hota hai?") == LanguageCode.MIXED_HI_EN
    assert (
        detect_language("Explain CNN", requested_mode=LanguageMode.HINDI)
        == LanguageCode.HINDI
    )

    # English path makes ZERO translation LLM calls
    llm = _FakeLLM(responses=["What is Machine Learning?", "मशीन लर्निंग का उपयोग [ML_Book.pdf, p. 4]।"])
    translator = Translator(llm)
    assert translator.to_english("What is ML?", source_language=LanguageCode.ENGLISH) == "What is ML?"
    assert translator.from_english("ML is...", target_language=LanguageCode.ENGLISH) == "ML is..."
    assert len(llm.calls) == 0

    # Hindi path translates both ways preserving citations & technical prompt rules
    en_q = translator.to_english("मशीन लर्निंग क्या है?", source_language=LanguageCode.HINDI)
    assert en_q == "What is Machine Learning?"
    assert "technical terms" in str(llm.calls[0][0][0].content).lower()

    hi_ans = translator.from_english(
        "ML is used [ML_Book.pdf, p. 4].",
        target_language=LanguageCode.HINDI,
    )
    assert "[ML_Book.pdf, p. 4]" in hi_ans
    assert "NEVER translate filenames" in str(llm.calls[1][0][0].content) or "inline citations" in str(llm.calls[1][0][0].content).lower()

    # EN->HI provider failure gracefully falls back to English answer
    failing_llm = _FakeLLM(error=ExternalServiceError("outage"))
    fallback_ans = Translator(failing_llm).from_english(
        "English fallback answer [ML_Book.pdf, p. 2].",
        target_language=LanguageCode.HINDI,
    )
    assert fallback_ans == "English fallback answer [ML_Book.pdf, p. 2]."


def test_query_rewriter_skips_unnecessary_calls_and_rewrites_followups():
    llm = _FakeLLM(responses=["How does Random Forest prevent overfitting?"])
    rewriter = QueryRewriter(llm)

    # First turn -> no LLM call
    q1, changed1 = rewriter.rewrite_if_needed(question="What is Random Forest?", history=[])
    assert (q1, changed1) == ("What is Random Forest?", False)
    assert len(llm.calls) == 0

    history = [
        HistoryMessage(role="user", content="What is Random Forest?"),
        HistoryMessage(role="assistant", content="An ensemble of decision trees."),
    ]
    # Standalone question -> no LLM call
    q2, changed2 = rewriter.rewrite_if_needed(
        question="Define logistic regression loss function clearly",
        history=history,
    )
    assert (q2, changed2) == ("Define logistic regression loss function clearly", False)
    assert len(llm.calls) == 0

    # Follow-up with pronoun -> rewritten
    q3, changed3 = rewriter.rewrite_if_needed(
        question="How does it prevent overfitting?",
        history=history,
    )
    assert changed3 is True
    assert "Random Forest" in q3
    assert len(llm.calls) == 1

    # Provider failure -> falls back to original English query
    broken = QueryRewriter(_FakeLLM(error=ExternalServiceError("down")))
    q4, changed4 = broken.rewrite_if_needed(
        question="Explain it more",
        history=history,
    )
    assert (q4, changed4) == ("Explain it more", False)


def test_rag_generator_retriever_citations_missing_evidence_evaluator_and_summarizer():
    settings = _make_settings()
    llm = _FakeLLM(responses=["Supervised learning uses labeled data [ML_Book.pdf, p. 4]."])
    gen = RAGGenerator(llm=llm, settings=settings)

    # Empty retrieval -> explicit insufficient evidence, ZERO LLM calls, ZERO citations
    empty_res = gen.generate(question="Unknown question?", chunks=[])
    assert empty_res.insufficient_evidence is True
    assert empty_res.answer == INSUFFICIENT_EVIDENCE_MESSAGE
    assert empty_res.citations == []
    assert len(llm.calls) == 0

    # Real retrieval -> metadata preserved, max_output_tokens=600 passed
    sample_chunk = _chunk("Supervised learning uses labeled training data.", page=4, idx=2)

    class _FakeVectorRepo(VectorStoreRepository):
        def upsert_embeddings(self, *, user_id, document_id, chunk_embeddings):
            return 0

        def similarity_search(self, *, user_id, query_embedding, top_k=5, min_score=0.0, document_ids=None):
            return [sample_chunk]

        def delete_by_document(self, *, user_id, document_id):
            return 0

    embedder = _FakeEmbedder()
    retriever = RAGRetriever(embedding_provider=embedder, vector_repo=_FakeVectorRepo())
    retrieved = retriever.retrieve(user_id=uuid.uuid4(), query="What is supervised learning?")
    assert retrieved == [sample_chunk]

    res = gen.generate(question="What is supervised learning?", chunks=retrieved)
    assert res.insufficient_evidence is False
    assert res.total_input_tokens <= 2000
    assert llm.calls[0][1] == 600  # separate 600-token output cap
    assert len(res.citations) == 1
    assert res.citations[0]["filename"] == "ML_Book.pdf"
    assert res.citations[0]["page_number"] == 4
    assert res.citations[0]["document_deleted"] is False
    assert len(build_citations([sample_chunk, sample_chunk])) == 1  # deduplicated

    # Evaluator disabled vs. invalid JSON graceful degradation
    disabled = GroundingEvaluator(_FakeLLM(), enabled=False).evaluate(
        question="q", answer="a", chunks=retrieved
    )
    assert disabled.enabled is False and disabled.grounded is None

    bad_eval = GroundingEvaluator(_FakeLLM(responses=["not json"]), enabled=True).evaluate(
        question="q", answer="a", chunks=retrieved
    )
    assert bad_eval.enabled is True and bad_eval.grounded is None
    assert "evaluation_unavailable" in bad_eval.issues

    # Rolling summarizer uses independent prompt
    summarizer = ConversationSummarizer(_FakeLLM(responses=["User asked about ML basics."]))
    summary, tok_count = summarizer.update_summary(
        existing_summary="",
        messages_to_fold=[HistoryMessage(role="user", content="What is ML?")],
    )
    assert "ML basics" in summary
    assert tok_count > 0
