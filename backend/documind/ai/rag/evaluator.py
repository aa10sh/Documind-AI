"""Optional automated grounding quality checker (not a guarantee of correctness)."""

import json
from collections.abc import Sequence
from dataclasses import dataclass, field

from langchain_core.messages import HumanMessage

from backend.documind.ai.memory.context_budget import format_chunk_header
from backend.documind.ai.prompts import load_prompt
from backend.documind.ai.providers.llm_provider import LLMProvider
from backend.documind.core.exceptions import ExternalServiceError
from backend.documind.core.logging import logger
from backend.documind.db.repositories.vector_base import RetrievedChunk


@dataclass(frozen=True)
class GroundingEvaluation:
    """Quality-check signal for an answer; never treated as proof of factual accuracy."""

    enabled: bool
    grounded: bool | None
    confidence: float | None
    issues: list[str] = field(default_factory=list)


class GroundingEvaluator:
    """Toggleable LLM-based quality check comparing draft answer against retrieved chunks."""

    def __init__(
        self,
        llm: LLMProvider,
        *,
        enabled: bool = False,
        max_output_tokens: int = 200,
    ) -> None:
        self.llm = llm
        self.enabled = enabled
        self.max_output_tokens = max_output_tokens

    def evaluate(
        self,
        *,
        question: str,
        answer: str,
        chunks: Sequence[RetrievedChunk],
    ) -> GroundingEvaluation:
        if not self.enabled:
            return GroundingEvaluation(enabled=False, grounded=None, confidence=None)

        context = "\n\n".join(
            f"{format_chunk_header(chunk)}\n{chunk.content}" for chunk in chunks
        )
        prompt = load_prompt("eval_grounding").format(
            context=context,
            question=question,
            answer=answer,
        )
        try:
            raw = self.llm.generate(
                [HumanMessage(content=prompt)],
                max_output_tokens=self.max_output_tokens,
            ).strip()
            parsed = json.loads(raw)
            return GroundingEvaluation(
                enabled=True,
                grounded=bool(parsed.get("grounded")),
                confidence=float(parsed.get("confidence", 0.0)),
                issues=[str(item) for item in parsed.get("issues", [])],
            )
        except (ExternalServiceError, json.JSONDecodeError, TypeError, ValueError):
            logger.warning("Grounding evaluation unavailable or returned invalid JSON")
            return GroundingEvaluation(
                enabled=True,
                grounded=None,
                confidence=None,
                issues=["evaluation_unavailable"],
            )
