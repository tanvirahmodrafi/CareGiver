"""Extraction orchestrator: picks the extractor per document type and post-checks the output."""
from __future__ import annotations

import logging

from app.core.config import get_settings
from app.domain.extraction import rules, spreadsheet_map
from app.domain.extraction.grounding import grounding_check
from app.domain.extraction.schema import ExtractionResult, InvoiceOut
from app.domain.pages import PageResult
from app.infrastructure.llm import openrouter as llm

log = logging.getLogger(__name__)


def choose_extractor() -> str:
    s = get_settings()
    if s.extractor == "rules":
        return "rules"
    if s.extractor == "llm" or llm.available():
        return "llm"
    return "rules"


def extract_document(pages: list[PageResult], kind: str, client=None) -> tuple[ExtractionResult, str, list[dict]]:
    """Returns (result, extractor_name, llm_usage)."""
    usages: list[dict] = []
    invoices: list[InvoiceOut] = []
    text_pages = list(pages)
    used = set()

    if kind in ("xlsx", "xls", "csv"):
        rest = []
        for p in pages:
            if p.tables and spreadsheet_map.can_map(p):
                invoices.extend(spreadsheet_map.extract_sheet(p))
                used.add("columns")
            else:
                rest.append(p)
        text_pages = [p for p in rest if p.tables]  # unmapped sheets -> text extractor

    if text_pages:
        name = choose_extractor() if client is None else "llm"
        if name == "llm":
            try:
                res, usages = llm.extract(text_pages, client=client)
            except (llm.LLMTransientError, llm.LLMAPIError, llm.LLMUnavailable) as e:
                if not invoices:   # nothing else was extracted: let the worker retry or fail the document
                    raise
                # e.g. a notes sheet next to a column-mapped invoice sheet: keep what we have, don't fail the file
                log.warning("LLM failed on leftover sheets, using rules instead: %s", e)
                usages = [{"error": str(e)[:300], "fallback": "rules", "pages": [p.label or p.page_no for p in text_pages]}]
                res, name = rules.extract(text_pages), "rules"
        else:
            res = rules.extract(text_pages)
        used.add(name)
        by_page = {p.page_no: p.text for p in text_pages}
        all_text = "\n".join(by_page.values())
        for inv in res.invoices:
            if inv.page_start and inv.page_end:
                src = "\n".join(t for n, t in by_page.items() if inv.page_start <= n <= inv.page_end) or all_text
            else:
                src = all_text
            grounding_check(inv, src)
        invoices.extend(res.invoices)

    return ExtractionResult(is_invoice_document=bool(invoices), invoices=invoices), "+".join(sorted(used)) or "none", usages
