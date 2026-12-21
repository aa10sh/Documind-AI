"""Cached loader for independently maintainable markdown prompt files."""

from functools import lru_cache
from pathlib import Path

PROMPTS_DIR: Path = Path(__file__).resolve().parent


@lru_cache(maxsize=32)
def load_prompt(name: str) -> str:
    """Load a prompt template from ``backend/documind/ai/prompts/<name>.md``."""
    filename = name if name.endswith(".md") else f"{name}.md"
    path = (PROMPTS_DIR / filename).resolve()
    if not path.is_relative_to(PROMPTS_DIR.resolve()) or not path.is_file():
        raise FileNotFoundError(f"Prompt template not found: {filename}")
    return path.read_text(encoding="utf-8").strip()


def clear_prompt_cache() -> None:
    """Clear cached prompt contents (useful in tests or prompt hot-reload)."""
    load_prompt.cache_clear()
