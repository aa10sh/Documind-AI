"""Injectable LLM provider interface and OpenAI ChatOpenAI adapter.

Verified against installed ``langchain-openai 0.3.35``:
``ChatOpenAI`` supports ``model``, ``api_key``, ``temperature``, and ``max_tokens``
as first-class validated Pydantic fields.
"""

from abc import ABC, abstractmethod
from collections.abc import Iterator, Sequence

from langchain_core.messages import BaseMessage
from langchain_openai import ChatOpenAI
from openai import OpenAIError

from backend.documind.core.config import Settings
from backend.documind.core.exceptions import BadRequestError, ExternalServiceError
from backend.documind.core.logging import logger


class LLMProvider(ABC):
    """Contract for chat completion generation (easily mocked in tests)."""

    @property
    @abstractmethod
    def model_name(self) -> str:
        """Active model identifier."""

    @property
    @abstractmethod
    def max_output_tokens(self) -> int:
        """Configured maximum output tokens for generation."""

    @abstractmethod
    def generate(
        self,
        messages: Sequence[BaseMessage],
        *,
        max_output_tokens: int | None = None,
    ) -> str:
        """Generate text from structured chat messages."""

    def stream(
        self,
        messages: Sequence[BaseMessage],
        *,
        max_output_tokens: int | None = None,
    ) -> Iterator[str]:
        """Yield incremental text chunks (defaults to single-chunk generate)."""
        yield self.generate(messages, max_output_tokens=max_output_tokens)


class OpenAILLMProvider(LLMProvider):
    """OpenAI ChatOpenAI implementation driven strictly by centralized Settings."""

    def __init__(self, settings: Settings) -> None:
        if not settings.openai_api_key:
            raise BadRequestError("OPENAI_API_KEY is not configured.")
        self._model_name = settings.openai_chat_model
        self._max_output_tokens = settings.max_output_tokens
        self._temperature = settings.openai_temperature
        self._api_key = settings.openai_api_key.get_secret_value()

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def max_output_tokens(self) -> int:
        return self._max_output_tokens

    def _build_client(self, max_tokens: int) -> ChatOpenAI:
        return ChatOpenAI(
            model=self._model_name,
            api_key=self._api_key,
            temperature=self._temperature,
            max_tokens=max_tokens,
        )

    def generate(
        self,
        messages: Sequence[BaseMessage],
        *,
        max_output_tokens: int | None = None,
    ) -> str:
        token_cap = (
            self._max_output_tokens
            if max_output_tokens is None
            else min(max_output_tokens, self._max_output_tokens)
        )
        try:
            client = self._build_client(token_cap)
            response = client.invoke(list(messages))
            content = response.content
            return content if isinstance(content, str) else str(content)
        except (OpenAIError, OSError, ValueError) as exc:
            logger.error(f"OpenAI LLM call failed: {type(exc).__name__}")
            raise ExternalServiceError(
                "Language model service failed to generate a response."
            ) from exc

    def stream(
        self,
        messages: Sequence[BaseMessage],
        *,
        max_output_tokens: int | None = None,
    ) -> Iterator[str]:
        token_cap = (
            self._max_output_tokens
            if max_output_tokens is None
            else min(max_output_tokens, self._max_output_tokens)
        )
        try:
            client = self._build_client(token_cap)
            for chunk in client.stream(list(messages)):
                piece = chunk.content if isinstance(chunk.content, str) else str(chunk.content)
                if piece:
                    yield piece
        except (OpenAIError, OSError, ValueError) as exc:
            logger.error(f"OpenAI LLM stream failed: {type(exc).__name__}")
            raise ExternalServiceError(
                "Language model service failed while streaming a response."
            ) from exc
