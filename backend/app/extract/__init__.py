"""Extraction orchestrator: picks the extractor per document type and post-checks the output."""
from __future__ import annotations

import logging
import re

from app.config import get_settings
from app.extract import llm, rules, spreadsheet_map
from app.extract.normalize import norm_text
from app.extract.schema import FIELDS, ExtractionResult, InvoiceOut
from app.ingest.types import PageResult

log = logging.getLogger(__name__)


def _digits(s: str) -> str:
    return re.sub(r"[^\d]", "", s or "")


def grounding_check(inv: InvoiceOut, source_text: str) -> list[str]:
    """Verify that each extracted value can be found in the source. Returns ungrounded field names
    and lowers their confidence. Catches values the model may have invented or computed."""
    src = norm_text(source_text)
    src_digits = _digits(source_text)
    bad = []
    for f in FIELDS:
        v = getattr(inv, f)
        if v is None:
            continue
        ok = True
        if f in ("subtotal", "tax", "total"):
            # the number's digits (e.g. 1375.00 -> 137500 or 1375) must appear in the text
            dv = f"{abs(v):.2f}"
            ok = _digits(dv) in src_digits or _digits(dv.rstrip("0").rstrip(".")) in src_digits
        elif f in ("invoice_number", "supplier_name", "customer_name"):
            ok = norm_text(str(v)) in src or norm_text(str(v)).replace(" ", "") in src.replace(" ", "")
        elif f == "invoice_date":
            ev = getattr(inv.evidence, f)
            ok = bool(ev) and norm_text(ev) in src
        if not ok:
            bad.append(f)
            setattr(inv.confidence, f, min(getattr(inv.confidence, f), 0.3))
    if bad:
        note = f"Values not found verbatim in source: {', '.join(bad)}"
        inv.uncertain_notes = f"{inv.uncertain_notes}; {note}" if inv.uncertain_notes else note
    return bad


def choose_extractor() -> str:
    s = get_settings()
    if s.extractor == "rules":
        return "rules"
    if s.extractor == "claude" or llm.available():
        return "claude"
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
        name = choose_extractor() if client is None else "claude"
        if name == "claude":
            res, usages = llm.extract(text_pages, client=client)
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
