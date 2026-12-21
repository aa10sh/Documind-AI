"""Optional follow-up query rewriter that avoids unnecessary LLM calls."""

import re
from collections.abc import Sequence

from langchain_core.messages import HumanMessage

from backend.documind.ai.memory.context_budget import HistoryMessage
from backend.documind.ai.prompts import load_prompt
from backend.documind.ai.providers.llm_provider import LLMProvider
from backend.documind.core.exceptions import ExternalServiceError
from backend.documind.core.logging import logger

# Pronouns / deictic phrases indicating a question depends on prior turns.
_FOLLOWUP_RE = re.compile(
    r"\b(it|its|this|that|these|those|they|them|their|he|she|him|her|same|"
    r"previous|above|earlier|more about|explain more|what about|how about|"
    r"give an example|why so|compare it|elaborate)\b",
    re.IGNORECASE,
)


def needs_query_rewrite(
    question: str,
    history: Sequence[HistoryMessage],
) -> bool:
    """Return True only when history exists and the query appears context-dependent."""
    if not history:
        return False
    words = question.strip().split()
    if len(words) <= 4:
        return True
    return bool(_FOLLOWUP_RE.search(question))


class QueryRewriter:
    """Rewrites follow-up questions into standalone English retrieval queries."""

    def __init__(self, llm: LLMProvider, *, max_output_tokens: int = 120) -> None:
        self.llm = llm
        self.max_output_tokens = max_output_tokens

    def rewrite_if_needed(
        self,
        *,
        question: str,
        history: Sequence[HistoryMessage],
    ) -> tuple[str, bool]:
        """Return ``(effective_query, was_rewritten)`` without extra calls if unnecessary."""
        clean_q = question.strip()
        if not needs_query_rewrite(clean_q, history):
            return clean_q, False

        recent = history[-6:]
        history_text = "\n".join(
            f"{m.role.capitalize()}: {m.content.strip()}" for m in recent
        )
        prompt = load_prompt("query_rewrite").format(
            history=history_text,
            question=clean_q,
        )
        try:
            rewritten = self.llm.generate(
                [HumanMessage(content=prompt)],
                max_output_tokens=self.max_output_tokens,
            ).strip()
            if not rewritten:
                return clean_q, False
            return rewritten, True
        except ExternalServiceError:
            logger.warning("Query rewrite failed; falling back to original English query")
            return clean_q, False
