"""Claude-based invoice extraction with structured outputs and an anti-hallucination guard."""
from __future__ import annotations

import logging
import threading

import anthropic

from app.config import get_settings
from app.extract.schema import ExtractionResult
from app.extract.segment import pack_chunks, render, split_invoices
from app.ingest.types import PageResult

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """You extract invoice and receipt data from document text for an accounts-payable system.
The text comes from PDF text layers, OCR of scans/photos, or spreadsheet exports, so it may contain OCR noise,
broken table layouts and page markers like "=== PAGE 12 ===".

Rules:
- Return one entry in `invoices` per distinct invoice/receipt found. A document may contain many invoices;
  an invoice may span several pages. Set page_start/page_end from the PAGE markers.
- Only report values that are actually printed in the text. If a field is absent, illegible or you are not sure,
  return null for it and confidence 0. Never compute, infer or invent a missing value (e.g. do not calculate a
  total from line items, do not assume a currency that is not shown, do not guess a year).
- Copy invoice_number, supplier_name and customer_name exactly as written (fix only obvious OCR spacing).
- invoice_date: convert to YYYY-MM-DD only when the date is unambiguous. If day/month order is ambiguous
  (e.g. 03/04/2024 with no other hint), still convert using the document's locale cues, set confidence <= 0.5
  and explain in uncertain_notes.
- Amounts: plain numbers without currency symbols or thousands separators. Credit notes/negatives stay negative.
  `tax` is the total tax amount (sum VAT/GST/sales-tax lines if several are listed). `total` is the grand total / amount due.
- currency: ISO 4217 code. Map a symbol only when it is unambiguous from context ("$" alone is ambiguous between
  USD/CAD/AUD: use USD only if nothing suggests otherwise and lower confidence to 0.6).
- line_items: every billed line with description, quantity, unit_price, amount as printed; omit subtotal/tax/total rows.
- confidence: 0.9-1.0 clearly printed and labelled; 0.6-0.8 readable but unlabelled/OCR-noisy; <0.6 doubtful.
- evidence: a short verbatim snippet (<= 80 characters) copied from the text that shows each value.
- If the text contains no invoice or receipt, set is_invoice_document=false and return an empty list."""

_sem: threading.BoundedSemaphore | None = None
_client: anthropic.Anthropic | None = None


class LLMUnavailable(Exception):
    pass


def _get_client() -> anthropic.Anthropic:
    global _client, _sem
    if _client is None:
        s = get_settings()
        _client = anthropic.Anthropic(api_key=s.anthropic_api_key) if s.anthropic_api_key else anthropic.Anthropic()
        _sem = threading.BoundedSemaphore(s.claude_max_concurrency)
    return _client


def available() -> bool:
    s = get_settings()
    if s.extractor == "rules":
        return False
    import os
    return bool(s.anthropic_api_key or os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))


def extract_chunk(text: str, client: anthropic.Anthropic | None = None) -> tuple[ExtractionResult, dict]:
    s = get_settings()
    client = client or _get_client()
    sem = _sem or threading.BoundedSemaphore(1)
    with sem:
        resp = client.beta.messages.parse(
            model=s.claude_model,
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"effort": s.claude_effort},
            system=[{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": f"<document>\n{text}\n</document>\n\nExtract every invoice in the document."}],
            output_format=ExtractionResult,
        )
    usage = {"model": resp.model, "input_tokens": resp.usage.input_tokens, "output_tokens": resp.usage.output_tokens,
             "cache_read_tokens": getattr(resp.usage, "cache_read_input_tokens", None), "stop_reason": resp.stop_reason}
    if resp.stop_reason == "refusal":
        raise LLMUnavailable(f"Model declined the request: {getattr(resp.stop_details, 'category', None)}")
    if resp.stop_reason == "max_tokens" or resp.parsed_output is None:
        raise LLMUnavailable(f"Incomplete structured output (stop_reason={resp.stop_reason})")
    return resp.parsed_output, usage


def extract(pages: list[PageResult], client: anthropic.Anthropic | None = None) -> tuple[ExtractionResult, list[dict]]:
    s = get_settings()
    usable = [p for p in pages if p.text and not p.error]
    chunks = pack_chunks(split_invoices(usable), s.max_chars_per_extraction)
    merged = ExtractionResult(is_invoice_document=False, invoices=[])
    usages = []
    for chunk in chunks:
        res, usage = extract_chunk(render(chunk), client)
        usages.append(usage)
        merged.invoices.extend(res.invoices)
        merged.is_invoice_document = merged.is_invoice_document or res.is_invoice_document
    return merged, usages
