"""Modular Hindi <-> English translator preserving technical terms and citations."""

from langchain_core.messages import HumanMessage

from backend.documind.ai.prompts import load_prompt
from backend.documind.ai.providers.llm_provider import LLMProvider
from backend.documind.core.constants import LanguageCode
from backend.documind.core.exceptions import ExternalServiceError
from backend.documind.core.logging import logger


class Translator:
    """Translates Hindi queries to English and English answers back to Hindi.

    Skips LLM calls completely when source and target language are already English.
    """

    def __init__(self, llm: LLMProvider, *, max_output_tokens: int = 600) -> None:
        self.llm = llm
        self.max_output_tokens = max_output_tokens

    def to_english(self, text: str, *, source_language: LanguageCode) -> str:
        if source_language == LanguageCode.ENGLISH:
            return text.strip()
        prompt = load_prompt("translate_hi_to_en").format(text=text.strip())
        try:
            translated = self.llm.generate(
                [HumanMessage(content=prompt)],
                max_output_tokens=min(self.max_output_tokens, 300),
            ).strip()
            return translated or text.strip()
        except ExternalServiceError:
            logger.warning("Hindi->English translation failed; falling back to original query")
            raise

    def from_english(self, text: str, *, target_language: LanguageCode) -> str:
        if target_language == LanguageCode.ENGLISH:
            return text.strip()
        prompt = load_prompt("translate_en_to_hi").format(text=text.strip())
        try:
            translated = self.llm.generate(
                [HumanMessage(content=prompt)],
                max_output_tokens=self.max_output_tokens,
            ).strip()
            return translated or text.strip()
        except ExternalServiceError:
            logger.warning(
                "English->Hindi translation failed; returning English response as fallback"
            )
            return text.strip()
