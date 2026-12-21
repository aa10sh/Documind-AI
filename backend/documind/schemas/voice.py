"""Pydantic v2 schemas for voice transcription (editable transcript workflow)."""

from typing import Any

from pydantic import BaseModel, Field


class VoiceTranscriptionResponse(BaseModel):
    """Returned to the user for review/editing — never auto-submitted as chat."""

    transcript: str
    detected_language: str = Field(..., description="One of: en, hi, mixed_hi_en")
    duration_hint: float | None = None
    detection_metadata: dict[str, Any] = Field(default_factory=dict)
    model: str
    editable: bool = True
