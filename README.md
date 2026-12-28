# DocIntel: AI-powered document intelligence for invoices

Upload invoices and receipts as PDF (digital or scanned, up to 1000+ pages), JPG/PNG/TIFF, XLSX/XLS or CSV.
DocIntel extracts structured invoice data, validates the arithmetic, catches duplicates, cross-checks documents
against each other (PDF ↔ PDF, PDF ↔ Excel), routes doubtful records to a human review queue, and makes everything
searchable by keyword and by meaning, through a REST API and a web UI.

| | |
|---|---|
| Backend | Python 3.12 · FastAPI · Celery + Redis · SQLAlchemy |
| Document processing | PyMuPDF (text layer) · Tesseract 5 + OpenCV (OCR) · pandas / openpyxl / xlrd |
| AI extraction | LLM through [OpenRouter](https://openrouter.ai) (default `anthropic/claude-sonnet-5.6`) with strict JSON-schema output; deterministic fallbacks |
| Storage & search | PostgreSQL 17 · pgvector (HNSW) · full-text `tsvector` · pg_trgm |
| Embeddings | `BAAI/bge-small-en-v1.5` via fastembed (local, CPU) |
| Frontend | Next.js 16 (App Router) · React 19 · Tailwind 4 |

**Measured results** (rule-based extractor, 54 files / 80 labelled invoices; details in
[How it was tested](#how-it-was-tested) and [docs/evaluation_report.md](docs/evaluation_report.md)):
97.3 % field accuracy · 100 % document success rate · 5 / 5 corrupt files rejected with a reason ·
12 / 13 injected arithmetic errors routed to review · 4 / 4 duplicates caught ·
**1000-page PDF in 61 s (16 pages/s, 773 / 773 invoices)**.

## Where to find each deliverable

| Deliverable | Location |
|---|---|
| Setup instructions | [Quick start](#quick-start-docker) and [Local development](#local-development-without-docker) |
| Architecture diagram | [docs/architecture.md](docs/architecture.md) |
| Database schema | [docs/schema.md](docs/schema.md) |
| Backend API / frontend | `backend/app/` / `frontend/` |
| PDF, image, Excel and CSV pipelines | `backend/app/infrastructure/ingest/`: `pdf.py`, `image.py`, `spreadsheet.py` |
| Automated tests / test results | `backend/tests/` / [docs/test_results_2026-12-28.txt](docs/test_results_2026-12-28.txt) |
| Evaluation report and raw metrics | [docs/evaluation_report.md](docs/evaluation_report.md), `eval/results/` |
| AI prompts and AI-assistance disclosure | [docs/AI_DISCLOSURE.md](docs/AI_DISCLOSURE.md) |

---

## Quick start (Docker)

```bash
git clone https://github.com/tanvirahmodrafi/CareGiver.git && cd CareGiver
cp .env.example .env          # put your OpenRouter key in OPENROUTER_API_KEY; change API_KEY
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

Without `OPENROUTER_API_KEY` the system still runs end to end: PDFs and images use the rule-based extractor, and
spreadsheets always use the deterministic column mapper. `EXTRACTOR=llm|rules|auto` forces a choice.

### Secrets: `.env` vs `.env.example`

| File | In git? | Holds |
|---|---|---|
| `.env.example` | yes | every setting with a safe default and an **empty** `OPENROUTER_API_KEY`: the template for reviewers |
| `.env` | **no** (`.gitignore` has `.env` and `.env.*`, with `!.env.example`) | your real `OPENROUTER_API_KEY` and `API_KEY` |

`cp .env.example .env`, then paste the key (it starts with `sk-or-`) after `OPENROUTER_API_KEY=`. Docker Compose reads
`.env`; the backend also reads it when started from `backend/`. A real environment variable always wins over the file.
To use another model, set `OPENROUTER_MODEL` to any OpenRouter model id that supports structured outputs
(for example `openai/gpt-6.2-sol` or `google/gemini-4-neon`).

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

## How it was tested

Everything below is automated with pytest. The default run **never calls a real LLM**: `tests/conftest.py` blanks
`OPENROUTER_API_KEY` even if your `.env` holds one, and AI behaviour is tested against a fake OpenRouter server
(`tests/openrouter_fake.py`, an `httpx.MockTransport` that returns real OpenRouter-shaped replies and errors).

```bash
cd backend
createdb docintel_test                 # Postgres with pgvector; or point TEST_DATABASE_URL at an empty DB
.venv/bin/python -m pytest -v          # 117 tests, about 1 minute (the golden test is included)
.venv/bin/python -m pytest -m golden -s   # only the labelled-dataset evaluation, prints the metrics
```

> The API and pipeline tests empty the tables of the database in `TEST_DATABASE_URL` (default `docintel_test`)
> before each test, so never point it at a database with data you want to keep.

### What is covered

| Area | File | What the tests check |
|---|---|---|
| Document preprocessing & OCR | `test_ingest.py` (27) | type by magic bytes (not extension), fake/renamed/empty files; digital PDF text layer; scanned PDF → OCR; multi-page PDFs and truncated PDFs; OCR on noisy, rotated and low-resolution images; multi-frame TIFF; corrupt images |
| Spreadsheet parsing | `test_ingest.py`, `test_extract.py` | every sheet of a multi-sheet XLSX, legacy XLS, CSV delimiter and encoding sniffing; column mapping of invoice and line-item sheets |
| Document types | `test_golden_eval.py` | digital PDF, scanned PDF, multi-invoice PDF, PNG, JPG photo, TIFF, XLSX, XLS, CSV, corrupt and blank files, all through the real API |
| AI extraction | `test_extract.py` (17) | the exact OpenRouter request (URL, Bearer key, model, strict `json_schema`, `require_parameters`, temperature 0, page markers); strict schema closes every object; missing fields stay `null`; grounding rejects invented values and accepts reformatted numbers; truncated output; rule-based fallback; splitting a multi-invoice PDF; amount and ambiguous-date parsing |
| AI pipeline end to end | `test_pipeline_llm.py` (8) | upload → worker → LLM (fake) → validation → stored results, with token usage logged; AI outage then reprocess recovers; a spreadsheet keeps its column-mapped invoices when the AI is down |
| Validation | `test_validate.py` (12) | missing required fields, total ≠ subtotal + tax, line-item sums, rounding tolerance, invalid numbers and currency, future dates, low confidence → review, duplicate key, cross-verification |
| API endpoints | `test_api.py` (11) | auth, mixed upload → background processing → results, rejected files, filename sanitising, review flags and manual correction, duplicates, reprocess failed, keyword/semantic/hybrid search with filters, cross-verify PDF vs Excel, 404s, stats, file download |
| Failure scenarios | `test_llm_failures.py` (35), `test_pipeline_llm.py` | OpenRouter 408/429/5xx/529, network errors and timeouts are retried (5 s, 10 s, 20 s backoff, then the document fails with the reason); 400/401/402/403/404 fail at once with `OpenRouter API error …`; errors inside an HTTP 200; refusal, `finish_reason=length`, empty reply, non-JSON, schema mismatch; corrupt and blank uploads fail with a reason; bad `EXTRACTOR` setting is rejected |
| Architecture | `test_architecture.py` (6) | each layer imports only from the layers below it |
| Live model (opt-in) | `test_extract.py::test_live_openrouter_extraction` | one real OpenRouter call; runs only with `pytest -m live` and `LIVE_OPENROUTER_API_KEY` set |

### Evaluation on the labelled (golden) dataset

`eval/synth.py` generates a deterministic labelled dataset (seed 7): 54 files, 80 labelled invoices, across all the
document types above, with injected arithmetic errors, duplicates, OCR noise and 5 corrupt or blank files.
`test_golden_eval.py` regenerates it, uploads it through the real API, scores every field against the labels and fails
if accuracy or reliability drops below fixed gates. The full report is written to `eval/results/golden_pytest_rules.json`.

Latest measured run (rule-based extractor + column mapper, MacBook, local Postgres, 28 Dec 2026):

| Metric | Result | Gate |
|---|---|---|
| Field accuracy (8 header fields, 80 invoices) | **97.3 %** | ≥ 95 % |
| Invoice detection precision / recall | 98.8 % / 98.8 % | ≥ 97 % |
| Document success rate (valid files processed) | **100 %** (49 / 49) | 100 % |
| Failure rate (all files) | **9.3 %** (5 / 54, exactly the 5 corrupt or blank files, each with a reason) | = corrupt / total |
| Injected arithmetic errors sent to review | 12 / 13 | ≥ n − 1 |
| Duplicates caught | 4 / 4 | all |
| Processing time per document | avg 0.81 s · p50 1.01 s · p95 1.62 s (80.3 docs/min) | p95 ≤ 30 s |
| By type (avg) | CSV/XLS/XLSX 28–37 ms · digital PDF 35 ms · images 1.0–1.3 s · scanned PDF 1.6 s | |

Field accuracy is 100 % on every type except images (PNG/TIFF 98.4 %, phone-style JPG photos 76.6 %); the misses are
OCR misreads, listed per field in the JSON report. The 1000-page stress run and the Docker numbers are in
[docs/evaluation_report.md](docs/evaluation_report.md).

To measure the LLM itself on the same dataset (uses your OpenRouter credits, about 50 calls):

```bash
GOLDEN_EXTRACTOR=llm LIVE_OPENROUTER_API_KEY=sk-or-... .venv/bin/python -m pytest -m golden -s
# or against a running stack:
backend/.venv/bin/python eval/run_eval.py --api http://localhost:8000 --key "$API_KEY" --label openrouter
```

The latest test output is in [docs/test_results_2026-12-28.txt](docs/test_results_2026-12-28.txt)
(117 passed); [docs/test_results.txt](docs/test_results.txt) is the previous run, before the code was split into layers.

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
  ─▶ segment into invoices ─▶ extract: LLM via OpenRouter (strict JSON schema) │ column mapper │ rule fallback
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
| `OPENROUTER_API_KEY` | – | enables LLM extraction (keep it in `.env` only) |
| `OPENROUTER_MODEL` | `anthropic/claude-sonnet-5.6` | any OpenRouter model id with structured-output support |
| `OPENROUTER_BASE_URL` | `https://openrouter.ai/api/v1` | API base URL |
| `OPENROUTER_APP_NAME` / `OPENROUTER_SITE_URL` | `DocIntel` / – | optional attribution headers (`X-Title`, `HTTP-Referer`) |
| `EXTRACTOR` | `auto` | `auto` (LLM if a key is set), `llm`, `rules` |
| `LLM_MAX_TOKENS` / `LLM_TIMEOUT_S` | `16000` / `180` | output budget and per-request timeout |
| `LLM_TEMPERATURE` | unset | sent only if set; leave unset for Claude Sonnet 5.6, whose OpenRouter endpoints reject it (`404 No endpoints found`) |
| `API_KEY` | `dev-api-key-change-me` | API key for the REST API (held server-side by the UI proxy) |
| `PAGE_BATCH_SIZE` | `50` | pages per parallel OCR task |
| `OCR_DPI` | `300` | render resolution for OCR (200 is about 2× faster) |
| `MAX_UPLOAD_MB` | `200` | per-file upload limit |
| `LLM_MAX_CONCURRENCY` | `4` | concurrent LLM calls per worker process |

## Repository layout

```
backend/app/
  main.py          FastAPI app: middleware, router registration
  api/             HTTP layer: routes/ (documents, invoices, search, review, crossverify, stats) · schemas.py · deps.py (auth)
  worker/          Celery app + pipeline tasks
  services/        use cases: documents · pages · extraction · invoices · crossverify · search · stats · events
  domain/          business rules, no I/O
    extraction/    schema · normalize · segment · rules (regex extractor) · spreadsheet_map · grounding
    validation/    rules · duplicates · crossverify
    pages.py       PageResult and the file-reading errors
  infrastructure/  db/ (models, session) · ingest/ (detect, pdf, image OCR, spreadsheet) · llm/openrouter.py · embeddings.py
  core/config.py   settings
backend/tests/ pytest suite (see How it was tested)
frontend/      Next.js UI + server-side API proxy
eval/          synth.py (labelled dataset generator) · run_eval.py · results/
docs/          architecture · schema · evaluation report · test results · AI disclosure
```
