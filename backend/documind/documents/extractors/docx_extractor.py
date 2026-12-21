"""DOCX extractor reading paragraphs and tables in readable order."""

import io

from docx import Document as DocxDocument
from docx.opc.exceptions import PackageNotFoundError
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph

from backend.documind.core.exceptions import BadRequestError
from backend.documind.documents.extractors.base import DocumentExtractor, ExtractedPage


class DocxExtractor(DocumentExtractor):
    """Extracts paragraphs and tables cleanly from DOCX bytes."""

    def extract(self, data: bytes) -> list[ExtractedPage]:
        try:
            doc = DocxDocument(io.BytesIO(data))
        except (PackageNotFoundError, ValueError, KeyError) as exc:
            raise BadRequestError("DOCX file could not be opened or is corrupted.") from exc

        blocks: list[str] = []
        for child in doc.element.body.iterchildren():
            if isinstance(child, CT_P):
                text = Paragraph(child, doc).text.strip()
                if text:
                    blocks.append(text)
            elif isinstance(child, CT_Tbl):
                table = Table(child, doc)
                for row in table.rows:
                    cells = [cell.text.strip() for cell in row.cells]
                    if any(cells):
                        blocks.append(" | ".join(cells))

        combined = "\n".join(blocks).strip()
        return [
            ExtractedPage(
                page_number=1,
                text=combined,
                needs_ocr=False,
                ocr_applied=False,
            )
        ]
