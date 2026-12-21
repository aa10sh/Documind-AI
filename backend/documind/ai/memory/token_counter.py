"""Exact tiktoken token counting for text strings and assembled chat messages."""

from collections.abc import Sequence

import tiktoken
from langchain_core.messages import BaseMessage

# Standard OpenAI Chat Completions message framing estimate (GPT-4o / 3.5+ format).
# Note: framing overhead is model-dependent; this provides a conservative local
# estimate for hard client-side budgeting rather than a guarantee of provider-side
# exact token accounting.
TOKENS_PER_MESSAGE = 3
TOKENS_REPLY_PRIMER = 3


def get_encoding(model_name: str = "gpt-4o-mini") -> tiktoken.Encoding:
    """Return tiktoken encoding for the given OpenAI model (fallback cl100k_base)."""
    try:
        return tiktoken.encoding_for_model(model_name)
    except KeyError:
        return tiktoken.get_encoding("cl100k_base")


def count_text_tokens(text: str, *, model_name: str = "gpt-4o-mini") -> int:
    """Count exact tokens inside a single string."""
    if not text:
        return 0
    encoding = get_encoding(model_name)
    return len(encoding.encode(text, disallowed_special=()))


def count_message_tokens(
    message: BaseMessage,
    *,
    model_name: str = "gpt-4o-mini",
) -> int:
    """Count tokens for one LangChain message including OpenAI framing overhead."""
    content = message.content if isinstance(message.content, str) else str(message.content)
    encoding = get_encoding(model_name)
    total = TOKENS_PER_MESSAGE + len(encoding.encode(content, disallowed_special=()))
    if message.name:
        total += 1 + len(encoding.encode(message.name, disallowed_special=()))
    return total


def count_chat_messages_tokens(
    messages: Sequence[BaseMessage],
    *,
    model_name: str = "gpt-4o-mini",
) -> int:
    """Count exact total input tokens of the complete assembled message payload."""
    if not messages:
        return 0
    encoding = get_encoding(model_name)
    total = TOKENS_REPLY_PRIMER
    for message in messages:
        content = (
            message.content if isinstance(message.content, str) else str(message.content)
        )
        total += TOKENS_PER_MESSAGE + len(encoding.encode(content, disallowed_special=()))
        if message.name:
            total += 1 + len(encoding.encode(message.name, disallowed_special=()))
    return total
