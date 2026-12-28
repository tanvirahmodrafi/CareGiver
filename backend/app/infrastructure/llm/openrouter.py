"""LLM invoice extraction through OpenRouter, with schema-constrained JSON output and an anti-hallucination guard.

OpenRouter exposes an OpenAI-compatible Chat Completions API in front of many model providers. We call it with
plain httpx (no vendor SDK), ask for a strict JSON-schema response built from the Pydantic `ExtractionResult`
model, validate the reply with Pydantic, and classify failures so the worker can react correctly:

  LLMTransientError  network error, timeout, 408/409/429/5xx  -> worker retries with backoff
  LLMAPIError        400/401/402/403/404 etc. (won't fix itself) -> document fails with the reason
  LLMUnavailable     model replied but output is unusable       -> document fails with the reason
                     (refusal, cut off at max tokens, not JSON, wrong shape)
"""
from __future__ import annotations

import copy
import json
import logging
import re
import threading

import httpx
from pydantic import ValidationError

from app.core.config import get_settings
from app.domain.extraction.schema import ExtractionResult
from app.domain.extraction.segment import pack_chunks, render, split_invoices
from app.domain.pages import PageResult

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
- If the text contains no invoice or receipt, set is_invoice_document=false and return an empty list.
- Reply with the JSON object only."""

TRANSIENT_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 520, 522, 524, 529}


class LLMUnavailable(Exception):
    """The model answered, but the answer can't be used."""


class LLMAPIError(Exception):
    """The API rejected the request in a way a retry won't fix (bad key, no credits, bad model, ...)."""

    def __init__(self, status: int, message: str):
        super().__init__(f"OpenRouter API error {status}: {message}")
        self.status, self.message = status, message


class LLMTransientError(Exception):
    """Temporary failure (network, timeout, rate limit, provider overloaded). Safe to retry."""


_sem: threading.BoundedSemaphore | None = None
_client: httpx.Client | None = None
_lock = threading.Lock()


def _get_client() -> httpx.Client:
    global _client, _sem
    with _lock:
        if _client is None:
            s = get_settings()
            _client = httpx.Client(timeout=httpx.Timeout(s.llm_timeout_s, connect=10.0))
            _sem = threading.BoundedSemaphore(s.llm_max_concurrency)
    return _client


def available() -> bool:
    s = get_settings()
    return s.extractor != "rules" and bool(s.openrouter_api_key)


def _strict(schema: dict) -> dict:
    """Make a Pydantic JSON schema acceptable to strict structured outputs: every object closes its
    properties and lists all of them as required (optional values are already nullable), no defaults."""
    schema = copy.deepcopy(schema)

    def walk(node):
        if isinstance(node, dict):
            node.pop("default", None)
            node.pop("title", None)
            if node.get("type") == "object" and "properties" in node:
                node["additionalProperties"] = False
                node["required"] = list(node["properties"])
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(schema)
    return schema


RESPONSE_FORMAT = {"type": "json_schema",
                   "json_schema": {"name": "invoice_extraction", "strict": True,
                                   "schema": _strict(ExtractionResult.model_json_schema())}}


def _request_body(text: str) -> dict:
    s = get_settings()
    body = {
        "model": s.openrouter_model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"<document>\n{text}\n</document>\n\nExtract every invoice in the document."},
        ],
        "response_format": RESPONSE_FORMAT,
        "max_tokens": s.llm_max_tokens,
        # only route to providers that honour every parameter sent, so the JSON shape is enforced upstream too
        "provider": {"require_parameters": True},
    }
    if s.llm_temperature is not None:   # only for models that accept it; see Settings.llm_temperature
        body["temperature"] = s.llm_temperature
    return body


def _headers() -> dict:
    s = get_settings()
    h = {"Authorization": f"Bearer {s.openrouter_api_key}", "Content-Type": "application/json"}
    if s.openrouter_app_name:
        h["X-Title"] = s.openrouter_app_name   # optional OpenRouter attribution headers
    if s.openrouter_site_url:
        h["HTTP-Referer"] = s.openrouter_site_url
    return h


def _raise_for_error(status: int, err: dict | str | None):
    msg = (err.get("message") if isinstance(err, dict) else err) or "unknown error"
    if status in TRANSIENT_STATUS:
        raise LLMTransientError(f"OpenRouter {status}: {msg}")
    raise LLMAPIError(status, str(msg)[:500])


def _parse_content(content: str) -> ExtractionResult:
    raw = content.strip()
    fenced = re.match(r"^```(?:json)?\s*(.*?)\s*```$", raw, re.S)   # some models wrap JSON in a code fence
    if fenced:
        raw = fenced.group(1)
    try:
        return ExtractionResult.model_validate(json.loads(raw))
    except json.JSONDecodeError as e:
        raise LLMUnavailable(f"Model reply is not valid JSON ({e.msg} at char {e.pos})") from e
    except ValidationError as e:
        raise LLMUnavailable(f"Model reply does not match the invoice schema: {e.error_count()} error(s), "
                             f"first: {e.errors()[0]['loc']} {e.errors()[0]['msg']}") from e


def extract_chunk(text: str, client: httpx.Client | None = None) -> tuple[ExtractionResult, dict]:
    s = get_settings()
    client = client or _get_client()
    sem = _sem or threading.BoundedSemaphore(1)
    url = s.openrouter_base_url.rstrip("/") + "/chat/completions"
    try:
        with sem:
            r = client.post(url, headers=_headers(), json=_request_body(text))
    except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError) as e:
        raise LLMTransientError(f"{type(e).__name__}: {e}") from e

    try:
        body = r.json()
    except ValueError:
        body = None
    if r.status_code >= 400:
        _raise_for_error(r.status_code, (body or {}).get("error") if isinstance(body, dict) else r.text[:300])
    if not isinstance(body, dict):
        raise LLMTransientError(f"OpenRouter returned a non-JSON body (HTTP {r.status_code})")
    if body.get("error"):                       # OpenRouter can report upstream errors inside a 200 response
        err = body["error"]
        _raise_for_error(int(err.get("code") or 502) if str(err.get("code", "")).isdigit() else 502, err)

    choices = body.get("choices") or []
    if not choices:
        raise LLMUnavailable("OpenRouter response has no choices")
    choice = choices[0]
    msg = choice.get("message") or {}
    finish = choice.get("finish_reason") or choice.get("native_finish_reason")
    u = body.get("usage") or {}
    usage = {"model": body.get("model", s.openrouter_model), "provider": body.get("provider"),
             "input_tokens": u.get("prompt_tokens"), "output_tokens": u.get("completion_tokens"),
             "cost": u.get("cost"), "finish_reason": finish}
    if msg.get("refusal"):
        raise LLMUnavailable(f"Model declined the request: {msg['refusal']}")
    if finish == "length":
        raise LLMUnavailable("Model output was cut off at the token limit (raise LLM_MAX_TOKENS)")
    if not msg.get("content"):
        raise LLMUnavailable(f"Model returned an empty reply (finish_reason={finish})")
    return _parse_content(msg["content"]), usage


def extract(pages: list[PageResult], client: httpx.Client | None = None) -> tuple[ExtractionResult, list[dict]]:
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
