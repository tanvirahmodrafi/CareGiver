# Architecture

```mermaid
flowchart LR
    U[Browser<br/>Next.js UI] -->|/api/proxy/* <br/>no API key in browser| W[Next.js server<br/>route-handler proxy]
    W -->|X-API-Key| A[FastAPI API<br/>auth · rate limit · upload validation]
    A -->|stream to disk + sha256| S[(File storage<br/>volume / S3-compatible)]
    A -->|metadata, results| P[(PostgreSQL 17<br/>+ pgvector + pg_trgm)]
    A -->|enqueue| R[(Redis<br/>broker + results)]
    R --> WK[Celery worker<br/>queue: default]
    R --> OCR[Celery OCR workers<br/>queue: ocr · scale N]
    WK -->|large PDF: chord fan-out| OCR
    OCR -->|PyMuPDF text / Tesseract OCR| P
    WK -->|JSON-schema output| C[OpenRouter API<br/>anthropic/claude-sonnet-5.6]
    WK -->|bge-small embeddings<br/>local ONNX| P
```

## Code layers

The backend (`backend/app/`) is layered. Dependencies only point downwards, and `tests/test_architecture.py` fails if a
module breaks the rule.

| Layer | Holds | May import |
|---|---|---|
| `api/` | HTTP routes, request/response schemas, API-key check | everything below |
| `worker/` | Celery app and pipeline tasks (retries, fan-out, status) | `services` and below |
| `services/` | Use cases: store an upload, extract, save and correct invoices, search, cross-verify, stats | `infrastructure`, `domain`, `core` |
| `infrastructure/` | Database, file readers and OCR, OpenRouter client, embeddings | `domain`, `core` |
| `domain/` | Business rules without I/O: extraction schema, parsing, segmentation, grounding, validation, duplicates | `core` |
| `core/` | Settings | nothing |

## Processing pipeline

```mermaid
sequenceDiagram
    participant UI
    participant API
    participant Q as Redis/Celery
    participant OCR as OCR workers
    participant X as Extract worker
    participant DB as Postgres
    UI->>API: POST /api/documents (multipart, many files)
    API->>API: sanitize name · size cap · magic-byte sniff · sha256
    API->>DB: documents row (queued | failed if corrupt header)
    API->>Q: process_document(id)
    API-->>UI: 202 + ids
    Q->>X: process_document
    alt PDF > 50 pages
        X->>Q: chord(read_page_batch × ⌈pages/50⌉)
        Q->>OCR: page batches in parallel
        OCR->>DB: pages(text, ocr_conf, tsv) · pages_done += n
        Q->>X: finalize_document
    else small PDF / image / spreadsheet
        X->>DB: pages
    end
    X->>X: segment invoices → pack ≤60k-char chunks
    X->>X: LLM via OpenRouter, strict JSON schema (or column mapper for sheets / rules fallback)
    X->>X: grounding check (values must appear in source)
    X->>DB: invoices · line_items · validation_issues
    X->>DB: page embeddings (pgvector)
    X->>DB: status = extracted | needs_review, processing_events
    UI->>API: poll /documents/{id}/status
```

## Key design decisions

| Decision | Why |
|---|---|
| **Python everywhere (FastAPI + Celery)** instead of NestJS + Python OCR service | OCR, PDF, pandas and the LLM SDK are all Python; one language removes a service boundary and a serialization layer. Celery provides what BullMQ would (retries, ack-late, chords). |
| **Text layer first, OCR only when needed** | PyMuPDF reads digital PDF text in ~5 ms/page; OCR costs ~1 s/page. A page is OCR'd only when it has < 25 characters of embedded text, so mixed PDFs (some scanned pages) work. |
| **OpenCV preprocessing + layout-aware line rebuild** | Median denoise, deskew, adaptive threshold and upscaling handle photos and poor scans. Tesseract's block segmentation reads tables column-by-column; we rebuild lines from word boxes so `Description Qty Unit Amount` rows stay intact for extraction. Low-confidence results are retried on the raw grayscale and the better one is kept. |
| **Per-page fan-out for large PDFs** | A 1000-page PDF is split into 50-page Celery tasks on a separate `ocr` queue so CPU-bound OCR scales horizontally (`--scale ocr-worker=N`) without starving extraction. Progress = pages done / pages total. |
| **Invoice segmentation before the LLM** | Long PDFs contain many invoices. Pages are grouped into invoices (invoice-number changes, "page 2 of 3" continuation markers) and packed into ≤60k-character chunks that never split an invoice. Smaller prompts are faster, cheaper and more accurate than one giant prompt. |
| **LLM through OpenRouter, strict JSON schema** | One OpenAI-compatible `POST /chat/completions` call per chunk with `response_format: json_schema` (`strict: true`, generated from the Pydantic `ExtractionResult`, every object closed) and `provider.require_parameters: true`, so only providers that enforce the schema serve the request. The reply is still validated with Pydantic. Each field carries a confidence and a verbatim evidence snippet. OpenRouter lets the model be swapped with one setting (`OPENROUTER_MODEL`) without code changes; plain `httpx` is used, no vendor SDK. |
| **No invented values — enforced, not just requested** | The prompt says "null if not printed". In addition, a deterministic **grounding check** verifies every returned value appears in the source text (numbers by digits, names by normalized substring). Ungrounded values drop to confidence 0.3 and the invoice is sent to review. |
| **Spreadsheets mapped deterministically** | Finance exports have headers. A synonym-based column mapper handles header-level and line-level sheets (grouping rows by invoice number) with confidence 1.0, no LLM cost, and scales to 100k rows. Sheets with unrecognizable headers fall back to the LLM. |
| **Rule-based extractor as fallback** | Without an API key (or if `EXTRACTOR=rules`) the system still works end-to-end with regex extraction; it is also the evaluation baseline. |
| **Validation as pure functions** | Rules run on plain dicts, so they re-run identically after a human correction. Tolerance-based arithmetic (Σ lines ≈ subtotal, subtotal + tax ≈ total, qty × price ≈ amount), required fields, date sanity, ISO currency, low confidence, duplicates (normalized supplier + number + total hash, and file sha256). |
| **Postgres for everything searchable** | `tsvector` + GIN for keyword search (with `ts_headline` snippets and an ILIKE fallback for codes), `pgvector` HNSW for semantic search, `pg_trgm` for fuzzy supplier/number filters. Hybrid mode fuses both rankings with Reciprocal Rank Fusion. One database means no sync between a primary store and a separate vector DB. |
| **Local embeddings (fastembed, bge-small-en-v1.5)** | Keeps search independent of the LLM provider. A 384-d ONNX model runs on CPU inside the worker image: no second vendor key, no per-call cost, document text never leaves the deployment. |
| **API key held server-side by the Next.js proxy** | The browser talks to `/api/proxy/*`; the Next.js server adds the `X-API-Key`. The key never ships to the client bundle. |

## Reliability

* `task_acks_late` + `reject_on_worker_lost`: a crashed worker's task is redelivered.
* Transient errors (DB, OpenRouter 408/429/5xx/timeout/connection) retry with exponential backoff (max 3), then the document goes to `failed` with the reason.
* Permanent OpenRouter errors (400 bad request, 401 bad key, 402 no credits, 403, 404 unknown model) fail the document at once with `OpenRouter API error <status>: <message>`; a refusal, truncated or non-JSON reply fails it with the reason. `Reprocess` re-runs it once fixed.
* If the LLM fails only on leftover sheets of a spreadsheet whose invoices were already read by the column mapper, those sheets fall back to the rule extractor and the error is logged in the processing history, so the file is not lost.
* Corrupt/password-protected/empty files fail fast with a clear error (no retries) and can be re-queued from the UI or `POST /api/documents/reprocess-failed`.
* A failure on one page or TIFF frame is recorded on that page; the rest of the document is still processed.
* A failing page batch never breaks the chord: `finalize_document` always runs and reports.
* Every stage writes a `processing_events` row (stage, status, duration, detail) — the audit trail behind the UI's History tab and the evaluation timings.

## Security

* API key auth (constant-time compare), CORS restricted to the UI origin, per-IP rate limiting (slowapi, Redis-backed).
* Uploads: extension allow-list **and** magic-byte sniffing (a renamed `.exe` is rejected), streaming size cap, filename sanitization (no path traversal), files stored under server-generated UUID names, never executed.
* Decompression-bomb guard for images (`MAX_IMAGE_PIXELS`), password-protected PDFs rejected.
* Original files are served with `nosniff`, `Content-Security-Policy: sandbox`; the UI renders search snippets without `innerHTML`.
* Containers run as non-root; Postgres/API ports bound to `127.0.0.1`; secrets only via env.
* LLM prompt-injection: the document text is placed in a `<document>` block, output is schema-constrained (it can only produce invoice fields), and every value is grounded against the source.
