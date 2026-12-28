"""PDF reading: embedded text layer when present, OCR fallback for scanned pages."""
from __future__ import annotations

import logging

import numpy as np
import pymupdf

from app.core.config import get_settings
from app.domain.pages import CorruptFileError, PageResult
from app.infrastructure.ingest.image import ocr_array

log = logging.getLogger(__name__)
pymupdf.TOOLS.mupdf_display_errors(False)


def _open(path: str) -> pymupdf.Document:
    try:
        doc = pymupdf.open(path, filetype="pdf")
    except Exception as e:
        raise CorruptFileError(f"Cannot open PDF: {e}") from e
    if doc.needs_pass:
        raise CorruptFileError("PDF is password protected")
    if doc.page_count == 0:
        raise CorruptFileError("PDF has no pages")
    return doc


def page_count(path: str) -> int:
    with _open(path) as doc:
        return doc.page_count


def _render(page: pymupdf.Page, dpi: int) -> np.ndarray:
    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB, alpha=False)
    return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)


def read_pages(path: str, start: int = 1, end: int | None = None) -> list[PageResult]:
    """Read pages [start, end] (1-based, inclusive). Each page fails independently."""
    s = get_settings()
    out: list[PageResult] = []
    with _open(path) as doc:
        end = min(end or doc.page_count, doc.page_count)
        for no in range(start, end + 1):
            try:
                page = doc.load_page(no - 1)
                text = page.get_text("text", sort=True).strip()
                if len(text) >= s.pdf_text_min_chars:
                    out.append(PageResult(page_no=no, text=text))
                    continue
                ocr_text, conf = ocr_array(_render(page, s.ocr_dpi))
                # keep any embedded text too (e.g. a scanned page with a stamped text header)
                merged = (text + "\n" + ocr_text).strip() if text else ocr_text
                out.append(PageResult(page_no=no, text=merged, ocr_used=True, ocr_confidence=conf))
            except Exception as e:
                log.exception("Failed to read page %s of %s", no, path)
                out.append(PageResult(page_no=no, error=f"Page read failed: {e}"))
    return out
