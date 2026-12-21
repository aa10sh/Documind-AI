"""Lightweight, zero-cost English, Hindi, and Hinglish (mixed_hi_en) detection."""

import re
from typing import Any

from backend.documind.core.constants import LanguageCode, LanguageMode

_DEVANAGARI_WORD_RE = re.compile(r"[\u0900-\u097F]+")
_LATIN_WORD_RE = re.compile(r"[A-Za-z]+")

# High-signal Roman Hindi / Hinglish function & conversational markers.
_HINGLISH_MARKERS = frozenset(
    {
        "kya",
        "hai",
        "hain",
        "hota",
        "hoti",
        "hote",
        "kaise",
        "kyu",
        "kyun",
        "mujhe",
        "mera",
        "meri",
        "mere",
        "batao",
        "bataiye",
        "samjhao",
        "samjha",
        "nahi",
        "nhi",
        "aur",
        "mein",
        "me",
        "isme",
        "iske",
        "iska",
        "uska",
        "uski",
        "kaun",
        "kahan",
        "kab",
        "kitna",
        "wala",
        "wali",
        "karo",
        "karna",
        "karni",
        "ki",
        "ka",
        "ke",
        "ko",
        "se",
        "par",
        "pe",
        "yeh",
        "ye",
        "woh",
        "wo",
        "kuch",
        "bahut",
        "matlab",
        "hum",
        "aap",
        "apna",
        "chahiye",
        "sakta",
        "sakti",
        "ho",
        "tha",
        "thi",
        "the",
    }
)


def classify_language_details(
    text: str,
    *,
    requested_mode: LanguageMode | str = LanguageMode.AUTO,
) -> tuple[LanguageCode, dict[str, Any]]:
    """Classify text into ``en``, ``hi``, or ``mixed_hi_en`` with diagnostic metadata."""
    mode = (
        requested_mode.value
        if isinstance(requested_mode, LanguageMode)
        else str(requested_mode)
    )
    if mode == LanguageCode.HINDI.value:
        return LanguageCode.HINDI, {"reason": "explicit_override", "mode": mode}
    if mode == LanguageCode.ENGLISH.value:
        return LanguageCode.ENGLISH, {"reason": "explicit_override", "mode": mode}
    if mode == LanguageCode.MIXED_HI_EN.value:
        return LanguageCode.MIXED_HI_EN, {"reason": "explicit_override", "mode": mode}

    devanagari_words = _DEVANAGARI_WORD_RE.findall(text or "")
    latin_words = [w for w in _LATIN_WORD_RE.findall((text or "").lower())]
    dev_count = len(devanagari_words)
    latin_count = len(latin_words)

    hinglish_hits = sum(1 for tok in latin_words if tok in _HINGLISH_MARKERS)
    non_marker_latin = latin_count - hinglish_hits

    meta: dict[str, Any] = {
        "devanagari_word_count": dev_count,
        "latin_word_count": latin_count,
        "hinglish_marker_hits": hinglish_hits,
    }

    # Case 1: Devanagari present alongside meaningful English words -> mixed_hi_en
    if dev_count >= 1 and latin_count >= 2:
        meta["reason"] = "devanagari_and_english_mixed"
        return LanguageCode.MIXED_HI_EN, meta

    # Case 2: Predominantly Devanagari Hindi
    if dev_count >= 1:
        meta["reason"] = "devanagari_script"
        return LanguageCode.HINDI, meta

    # Case 3: Roman script with Hinglish markers
    if hinglish_hits >= 2:
        if non_marker_latin >= 2:
            meta["reason"] = "roman_hinglish_code_switch"
            return LanguageCode.MIXED_HI_EN, meta
        meta["reason"] = "roman_hindi"
        return LanguageCode.HINDI, meta

    if hinglish_hits == 1 and latin_count <= 4 and non_marker_latin <= 2:
        meta["reason"] = "roman_hindi_short"
        return LanguageCode.HINDI, meta

    meta["reason"] = "latin_english_default"
    return LanguageCode.ENGLISH, meta


def detect_language(
    text: str,
    *,
    requested_mode: LanguageMode | str = LanguageMode.AUTO,
) -> LanguageCode:
    """Return ``en``, ``hi``, or ``mixed_hi_en`` honoring explicit user overrides."""
    lang, _meta = classify_language_details(text, requested_mode=requested_mode)
    return lang
