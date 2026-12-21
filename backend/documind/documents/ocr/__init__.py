"""OCR provider abstraction with strict per-eligible-page limit reporting."""

from backend.documind.core.config import Settings
from backend.documind.core.constants import OCRProviderType
from backend.documind.documents.ocr.base import OCRProvider, OCRRunSummary
from backend.documind.documents.ocr.tesseract_ocr import TesseractOCRProvider
from backend.documind.documents.ocr.vision_ocr import DisabledVisionOCRProvider

__all__ = [
    "DisabledVisionOCRProvider",
    "OCRProvider",
    "OCRRunSummary",
    "TesseractOCRProvider",
    "create_ocr_provider",
]


def create_ocr_provider(settings: Settings) -> OCRProvider | None:
    """Return configured OCR provider, or None when OCR is disabled."""
    if not settings.enable_ocr or settings.ocr_provider == OCRProviderType.NONE:
        return None
    if settings.ocr_provider == OCRProviderType.TESSERACT:
        return TesseractOCRProvider(
            languages=settings.ocr_languages,
            dpi=settings.ocr_dpi,
        )
    if settings.ocr_provider == OCRProviderType.OPENAI_VISION:
        return DisabledVisionOCRProvider()
    return None
