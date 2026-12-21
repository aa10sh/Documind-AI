"""Rolling conversation summary updater using independent prompt template."""

from collections.abc import Sequence

from langchain_core.messages import HumanMessage

from backend.documind.ai.memory.context_budget import HistoryMessage
from backend.documind.ai.memory.token_counter import count_text_tokens
from backend.documind.ai.prompts import load_prompt
from backend.documind.ai.providers.llm_provider import LLMProvider


class ConversationSummarizer:
    """Compresses older thread turns into a concise rolling summary."""

    def __init__(
        self,
        llm: LLMProvider,
        *,
        max_words: int = 160,
        max_output_tokens: int = 250,
    ) -> None:
        self.llm = llm
        self.max_words = max_words
        self.max_output_tokens = max_output_tokens

    def update_summary(
        self,
        *,
        existing_summary: str,
        messages_to_fold: Sequence[HistoryMessage],
        model_name: str = "gpt-4o-mini",
    ) -> tuple[str, int]:
        """Fold older messages into ``existing_summary`` and return (summary, token_count)."""
        if not messages_to_fold:
            clean = existing_summary.strip()
            return clean, count_text_tokens(clean, model_name=model_name)

        formatted_turns = "\n".join(
            f"{m.role.capitalize()}: {m.content.strip()}" for m in messages_to_fold
        )
        prompt = load_prompt("conversation_summary").format(
            max_words=self.max_words,
            existing_summary=existing_summary.strip() or "(None yet)",
            new_messages=formatted_turns,
        )
        updated = self.llm.generate(
            [HumanMessage(content=prompt)],
            max_output_tokens=self.max_output_tokens,
        ).strip()
        return updated, count_text_tokens(updated, model_name=model_name)
