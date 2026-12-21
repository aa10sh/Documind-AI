"""Injectable embedding provider interface and OpenAI text-embedding-3-small adapter.

Verified against installed ``langchain-openai 0.3.35``:
``OpenAIEmbeddings`` accepts ``model``, ``dimensions``, and ``api_key``.
"""

from abc import ABC, abstractmethod
from collections.abc import Sequence

from langchain_openai import OpenAIEmbeddings
from openai import OpenAIError

from backend.documind.core.config import Settings
from backend.documind.core.exceptions import BadRequestError, ExternalServiceError
from backend.documind.core.logging import logger


class EmbeddingProvider(ABC):
    """Contract for generating fixed-dimension text embeddings."""

    @property
    @abstractmethod
    def model_name(self) -> str:
        """Active embedding model identifier."""

    @property
    @abstractmethod
    def dimensions(self) -> int:
        """Configured vector dimensionality (must match DB schema)."""

    @abstractmethod
    def embed_query(self, text: str) -> list[float]:
        """Embed a single search query."""

    @abstractmethod
    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed a batch of document chunks."""


class OpenAIEmbeddingProvider(EmbeddingProvider):
    """OpenAI embedding provider explicitly enforcing model & 1536 dimensions."""

    def __init__(self, settings: Settings) -> None:
        if not settings.openai_api_key:
            raise BadRequestError("OPENAI_API_KEY is not configured.")
        self._model_name = settings.openai_embedding_model
        self._dimensions = settings.openai_embedding_dimensions
        self._client = OpenAIEmbeddings(
            model=self._model_name,
            dimensions=self._dimensions,
            api_key=settings.openai_api_key.get_secret_value(),
        )

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def dimensions(self) -> int:
        return self._dimensions

    def _validate_vector(self, vector: list[float]) -> list[float]:
        if len(vector) != self._dimensions:
            raise ExternalServiceError(
                f"Embedding provider returned {len(vector)} dimensions; "
                f"expected {self._dimensions}."
            )
        return vector

    def embed_query(self, text: str) -> list[float]:
        try:
            vector = self._client.embed_query(text)
            return self._validate_vector(vector)
        except ExternalServiceError:
            raise
        except (OpenAIError, OSError, ValueError) as exc:
            logger.error(f"OpenAI query embedding failed: {type(exc).__name__}")
            raise ExternalServiceError(
                "Embedding service failed to vectorize query."
            ) from exc

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        try:
            vectors = self._client.embed_documents(list(texts))
            if len(vectors) != len(texts):
                raise ExternalServiceError(
                    "Embedding service returned unexpected vector count."
                )
            return [self._validate_vector(vec) for vec in vectors]
        except ExternalServiceError:
            raise
        except (OpenAIError, OSError, ValueError) as exc:
            logger.error(f"OpenAI document embedding failed: {type(exc).__name__}")
            raise ExternalServiceError(
                "Embedding service failed to vectorize document chunks."
            ) from exc
