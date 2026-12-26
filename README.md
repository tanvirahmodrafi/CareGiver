# DocIntel: AI-powered document intelligence for invoices

Upload invoices and receipts as PDF (digital or scanned, up to 1000+ pages), JPG/PNG/TIFF, XLSX/XLS or CSV.
DocIntel extracts structured invoice data, validates the arithmetic, catches duplicates, cross-checks documents
against each other (PDF ↔ PDF, PDF ↔ Excel), routes doubtful records to a human review queue, and makes everything
searchable by keyword and by meaning, through a REST API and a web UI.

| | |
|---|---|
| Backend | Python 3.12 · FastAPI · Celery + Redis · SQLAlchemy |
| Document processing | PyMuPDF (text layer) · Tesseract 5 + OpenCV (OCR) · pandas / openpyxl / xlrd |
| AI extraction | Claude (`claude-opus-5-5`) with structured outputs; deterministic fallbacks |
| Storage & search | PostgreSQL 17 · pgvector (HNSW) · full-text `tsvector` · pg_trgm |
| Embeddings | `BAAI/bge-small-en-v1.5` via fastembed (local, CPU) |
| Frontend | Next.js 16 (App Router) · React 19 · Tailwind 4 |

**Measured results** (rule-based extractor, 54 files / 80 labelled invoices, Docker on 2 vCPU; details in
[docs/evaluation_report.md](docs/evaluation_report.md)):
97.2 % field accuracy · 100 % document success rate · 5 / 5 corrupt files rejected with a reason ·
12 / 13 injected arithmetic errors routed to review · 4 / 4 duplicates caught ·
**1000-page PDF in 61 s (16 pages/s, 773 / 773 invoices)**.

---

## Quick start (Docker)

```bash
cp .env.example .env          # set ANTHROPIC_API_KEY to enable Claude extraction; change API_KEY
docker compose up -d --build  # postgres, redis, api, worker, ocr-worker, web
open http://localhost:3000    # UI
open http://localhost:8000/docs  # OpenAPI / Swagger
```

Generate sample documents to try it:

```bash
cd backend && python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt && cd ..
backend/.venv/bin/python eval/synth.py --out eval/dataset --n 40 --stress
```

Then drag files from `eval/dataset/` onto the upload page.

Without `ANTHROPIC_API_KEY` the system still runs end to end: PDFs and images use the rule-based extractor, and
spreadsheets always use the deterministic column mapper. `EXTRACTOR=claude|rules|auto` forces a choice.

Scale OCR horizontally: `docker compose up -d --scale ocr-worker=4`.

## Local development (without Docker)

Requirements: Python 3.12, Node 22+, PostgreSQL 15+ with the `vector` extension, Redis, Tesseract (`brew install tesseract`).

```bash
# backend
cd backend
python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
export DATABASE_URL=postgresql+psycopg://user:pass@localhost:5432/docintel REDIS_URL=redis://localhost:6379/0
.venv/bin/uvicorn app.main:app --reload                       # API on :8000
.venv/bin/celery -A app.worker.celery_app worker -Q default,ocr  # worker

# frontend
cd frontend && cp .env.local.example .env.local && npm install && npm run dev   # UI on :3000
```

## Tests

```bash
cd backend
createdb docintel_test   # Postgres with pgvector; or set TEST_DATABASE_URL
.venv/bin/python -m pytest -v
```

66 tests cover file detection and corrupted files, digital and scanned PDFs, OCR on noisy, rotated and low-resolution
images, multi-frame TIFF, multi-sheet XLSX, legacy XLS, CSV delimiter and encoding sniffing, Claude extraction
(mocked client: schema, nulls, grounding, refusal and truncation), rule and spreadsheet extraction, invoice segmentation,
validation rules, duplicates, cross-verification, and the API end to end (upload → background processing → results →
correction → reprocess → search). The latest run is in [docs/test_results.txt](docs/test_results.txt).
`pytest -m live` runs a real Claude call when `LIVE_ANTHROPIC_API_KEY` is set.

## Evaluation

```bash
backend/.venv/bin/python eval/run_eval.py --api http://localhost:8000 --key "$API_KEY" --stress
```

This uploads the labelled dataset through the live API, waits for processing, and reports field accuracy (overall,
per field, per input variant), invoice detection P/R, line-item F1, validation detection rates, success and failure rates,
and timing (avg/p50/p95, per page, per variant, 1000-page throughput). Results go to `eval/results/*.json`; the write-up is in
[docs/evaluation_report.md](docs/evaluation_report.md).

## API

All `/api/*` routes need the `X-API-Key` header. Interactive docs are at `/docs`.

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/documents` | Upload one or more files (multipart `files`). Returns `202` with accepted and rejected files |
| `GET` | `/api/documents` | List or filter (`status`, `needs_review`, `file_type`, `q`, pagination) |
| `GET` | `/api/documents/{id}` | Document, progress and processing history |
| `GET` | `/api/documents/{id}/status` | Lightweight progress for polling |
| `GET` | `/api/documents/{id}/results` | Extracted invoices with line items, confidence, evidence, issues and corrections |
| `GET` | `/api/documents/{id}/pages` | Extracted text per page or sheet (OCR flag and confidence) |
| `GET` | `/api/documents/{id}/file` | Original file |
| `POST` | `/api/documents/{id}/reprocess` | Re-run one document |
| `POST` | `/api/documents/reprocess-failed` | Re-queue every failed document |
| `DELETE` | `/api/documents/{id}` | Delete a document and its file |
| `GET` | `/api/invoices/{id}` | One invoice |
| `PATCH` | `/api/invoices/{id}` | Manual correction `{fields: {...}, line_items?: [...], mark_reviewed?, user?}`. Re-validates and logs an audit trail |
| `GET` | `/api/review-queue` | Invoices needing manual review, with reasons |
| `GET` | `/api/search?q=&mode=keyword\|semantic\|hybrid` | Search, with filters `supplier`, `invoice_number`, `date_from/to`, `min/max_total`, `status`, `needs_review`, `file_type` |
| `POST` | `/api/crossverify` | `{document_a, document_b}`: field-by-field comparison of matching invoices |
| `GET` | `/api/stats` | Counts, failure rate, avg/p95 processing time, issues by rule |

Example:

```bash
curl -H "X-API-Key: $API_KEY" -F files=@invoice.pdf -F files=@ledger.xlsx localhost:8000/api/documents
curl -H "X-API-Key: $API_KEY" "localhost:8000/api/search?q=office%20furniture&mode=semantic"
```

## How it works

```
upload ─▶ validate (type by magic bytes, size, name) ─▶ queue
  ─▶ read: PDF text layer │ OCR (OpenCV + Tesseract, 3-pass) │ spreadsheet parse (every sheet)
        large PDFs fan out as 50-page batches on the `ocr` queue
  ─▶ segment into invoices ─▶ extract: Claude structured output │ column mapper │ rule fallback
  ─▶ grounding check (every value must appear in the source)
  ─▶ validate (required fields, arithmetic, dates, currency, confidence, duplicates)
  ─▶ embed pages (pgvector) ─▶ status: extracted │ needs_review │ failed
```

* Architecture, design decisions, reliability and security: [docs/architecture.md](docs/architecture.md)
* Database schema (ER diagram, indexes): [docs/schema.md](docs/schema.md)
* Evaluation with measured metrics: [docs/evaluation_report.md](docs/evaluation_report.md)
* AI prompts and AI-assisted development disclosure: [docs/AI_DISCLOSURE.md](docs/AI_DISCLOSURE.md)

### Handling of missing or uncertain data

The extractor never fills a field it cannot see. Missing values are `null`. Each value carries a confidence score and a
verbatim evidence snippet. A grounding check rejects values that don't appear in the source text (for example a total the
model calculated instead of read). Ambiguous dates (`03/04/2024`) get confidence ≤ 0.5. Low-confidence identity or money
fields, any validation error, and duplicates all send the invoice to the review queue. There a person corrects values in
the UI, validation re-runs immediately, and every change is recorded (who, when, old → new).

## Configuration

See [.env.example](.env.example). Main settings:

| Variable | Default | Meaning |
|---|---|---|
| `ANTHROPIC_API_KEY` | – | enables Claude extraction |
| `CLAUDE_MODEL` / `CLAUDE_EFFORT` | `claude-opus-5-5` / `medium` | model and reasoning effort |
| `EXTRACTOR` | `auto` | `auto` (Claude if a key is set), `claude`, `rules` |
| `API_KEY` | `dev-api-key-change-me` | API key for the REST API (held server-side by the UI proxy) |
| `PAGE_BATCH_SIZE` | `50` | pages per parallel OCR task |
| `OCR_DPI` | `300` | render resolution for OCR (200 is about 2× faster) |
| `MAX_UPLOAD_MB` | `200` | per-file upload limit |
| `CLAUDE_MAX_CONCURRENCY` | `4` | concurrent Claude calls per worker process |

## Repository layout

```
backend/app/
  api/         REST routers (documents, invoices, search, review, cross-verify, stats)
  ingest/      detect.py (magic bytes) · pdf.py · image.py (OCR) · spreadsheet.py
  extract/     llm.py (Claude) · rules.py · spreadsheet_map.py · segment.py · schema.py · normalize.py
  validate/    rules.py · duplicates.py · crossverify.py
  search/      keyword / semantic / hybrid (RRF)
  worker/      Celery app + pipeline tasks
  db/          SQLAlchemy models + init
  services.py  persistence, revalidation, corrections
backend/tests/ pytest suite
frontend/      Next.js UI + server-side API proxy
eval/          synth.py (labelled dataset generator) · run_eval.py · results/
docs/          architecture · schema · evaluation report · test results · AI disclosure
```
