"""Shared enums, protocol constants, and upload allow-lists for DocuMind v2."""

from enum import Enum


class AppEnvironment(str, Enum):
    DEVELOPMENT = "development"
    TEST = "test"
    PRODUCTION = "production"


class DocumentStatus(str, Enum):
    UPLOADED = "uploaded"
    PROCESSING = "processing"
    COMPLETED = "completed"
    PARTIALLY_PROCESSED = "partially_processed"
    FAILED = "failed"
    DELETED = "deleted"


SEARCHABLE_DOCUMENT_STATUSES: frozenset[str] = frozenset(
    {
        DocumentStatus.COMPLETED.value,
        DocumentStatus.PARTIALLY_PROCESSED.value,
    }
)

ACTIVE_JOB_DOCUMENT_STATUSES: frozenset[str] = frozenset(
    {DocumentStatus.PROCESSING.value}
)

CLAIMABLE_DOCUMENT_STATUSES: frozenset[str] = frozenset(
    {
        DocumentStatus.UPLOADED.value,
        DocumentStatus.FAILED.value,
        DocumentStatus.PARTIALLY_PROCESSED.value,
    }
)


class MessageRole(str, Enum):
    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM = "system"


class MessageInputType(str, Enum):
    TEXT = "text"
    VOICE = "voice"


class MessageStatus(str, Enum):
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    INTERRUPTED = "interrupted"


class LanguageCode(str, Enum):
    ENGLISH = "en"
    HINDI = "hi"
    MIXED_HI_EN = "mixed_hi_en"


class LanguageMode(str, Enum):
    AUTO = "auto"
    ENGLISH = "en"
    HINDI = "hi"
    MIXED_HI_EN = "mixed_hi_en"


class StorageProviderType(str, Enum):
    LOCAL = "local"
    SUPABASE = "supabase"


class OCRProviderType(str, Enum):
    TESSERACT = "tesseract"
    OPENAI_VISION = "openai_vision"
    NONE = "none"


class STTProviderType(str, Enum):
    OPENAI = "openai"
    NONE = "none"


# Supported document extensions and MIME types
ALLOWED_DOCUMENT_EXTENSIONS: frozenset[str] = frozenset(
    {".pdf", ".docx", ".txt"}
)

ALLOWED_DOCUMENT_MIME_TYPES: dict[str, frozenset[str]] = {
    ".pdf": frozenset({"application/pdf"}),
    ".docx": frozenset(
        {
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/zip",
        }
    ),
    ".txt": frozenset({"text/plain", "application/octet-stream"}),
}

# Supported voice upload extensions and MIME types (browser MediaRecorder + common formats)
ALLOWED_AUDIO_EXTENSIONS: frozenset[str] = frozenset(
    {".webm", ".wav", ".mp3", ".m4a", ".ogg", ".mp4"}
)

ALLOWED_AUDIO_MIME_TYPES: frozenset[str] = frozenset(
    {
        "audio/webm",
        "video/webm",
        "audio/wav",
        "audio/x-wav",
        "audio/mpeg",
        "audio/mp3",
        "audio/mp4",
        "audio/m4a",
        "audio/x-m4a",
        "audio/ogg",
        "application/ogg",
    }
)

# Thread slot bounds (enforced at DB + service layer)
MIN_THREAD_SLOT = 1
MAX_THREAD_SLOT = 3

# Default cookie & CSRF header names
DEFAULT_SESSION_COOKIE_NAME = "documind_session"
DEFAULT_CSRF_HEADER_NAME = "X-CSRF-Token"
