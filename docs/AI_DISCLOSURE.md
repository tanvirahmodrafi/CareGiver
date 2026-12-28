# AI prompts and AI-assisted development disclosure

## 1. AI used *inside* the product

| Where | Model / tool | Purpose |
|---|---|---|
| `backend/app/infrastructure/llm/openrouter.py` | Any OpenRouter model (`anthropic/claude-sonnet-5.6` by default, configurable via `OPENROUTER_MODEL`) through OpenRouter's OpenAI-compatible chat completions API (`httpx`), strict JSON-schema output generated from a Pydantic schema | Invoice field + line-item extraction from document text |
| `backend/app/infrastructure/embeddings.py` | `BAAI/bge-small-en-v1.5` via `fastembed` (local ONNX) | Page embeddings for semantic search |
| `backend/app/infrastructure/ingest/image.py` | Tesseract 5 (LSTM) | OCR |

### Production extraction prompt (system prompt, cached)

```text
You extract invoice and receipt data from document text for an accounts-payable system.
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
```

User turn: `<document>\n{=== PAGE n === text …}\n</document>\n\nExtract every invoice in the document.`

Output schema: `ExtractionResult` in `backend/app/domain/extraction/schema.py` (enforced by structured outputs).
Safety nets around the model: grounding check (values must appear in source), validation rules, human review queue.

## 2. AI-assisted development

This repository was built with **Claude Code** (Anthropic's coding agent, model Claude Opus 5.5) acting as a pair-programmer
under the candidate's direction. The candidate set the requirements (the task PDF), chose the stack and architecture in a
planning step (FastAPI + Celery, an LLM for extraction (first the Claude API, later switched to OpenRouter), Postgres + pgvector, full scope), reviewed the plan, and reviewed the
resulting code, tests and measurements.

What the assistant did:
* Drafted the implementation plan from the assignment PDF.
* Wrote the backend, frontend, tests, synthetic dataset generator, evaluation harness and documentation.
* Ran the test suite and the evaluation, and iterated on failures that the runs exposed. Examples:
  the rule extractor taking an address number as the invoice number, Tesseract reading tables column by column
  (fixed with the layout-aware line rebuild), the "Continued on next page" footer breaking invoice segmentation,
  and cross-verification penalizing header-only spreadsheets.

Prompts given to the assistant (summarized): *"look at this file"* (the assignment), then the planning
choices above, then approval to implement the plan.

All metrics in `docs/evaluation_report.md` were **measured by running the code**, not estimated.
