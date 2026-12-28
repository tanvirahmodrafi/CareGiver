# Database schema

PostgreSQL 17 with `vector` (pgvector) and `pg_trgm`. Tables are created by `app.infrastructure.db.session.init_db()` (SQLAlchemy models in `backend/app/infrastructure/db/models.py`).

```mermaid
erDiagram
    documents ||--o{ pages : has
    documents ||--o{ invoices : contains
    documents ||--o{ processing_events : logs
    invoices ||--o{ line_items : has
    invoices ||--o{ validation_issues : flagged_by
    invoices ||--o{ corrections : audited_by
    invoices ||--o{ cross_checks : compared_in

    documents {
        uuid id PK
        text filename
        text storage_path
        char64 sha256 "file-level duplicate detection"
        text file_type "pdf|image|xlsx|xls|csv"
        bigint size_bytes
        int page_count
        int pages_done "progress"
        enum status "queued|processing|extracted|needs_review|approved|failed"
        text stage
        text error
        int attempts
        text extractor "llm|rules|columns"
        uuid duplicate_of
        int processing_ms
        jsonb meta
        timestamptz created_at
    }
    pages {
        int id PK
        uuid document_id FK
        int page_no "page or sheet index"
        text label "sheet name"
        text text "extracted text"
        bool ocr_used
        float ocr_confidence
        jsonb tables "spreadsheet rows"
        vector embedding "384-d, HNSW cosine"
        tsvector tsv "GIN full-text"
    }
    invoices {
        uuid id PK
        uuid document_id FK
        text source_ref
        int page_start
        int page_end
        text invoice_number "trgm index"
        date invoice_date
        text supplier_name "trgm index"
        text customer_name
        numeric subtotal
        numeric tax
        numeric total
        text currency
        jsonb field_confidence
        jsonb evidence "verbatim snippets"
        jsonb raw_extraction
        bool needs_review
        bool reviewed
        char64 dedup_key "supplier+number+total hash"
    }
    line_items {
        int id PK
        uuid invoice_id FK
        int position
        text description
        numeric quantity
        numeric unit_price
        numeric amount
    }
    validation_issues {
        int id PK
        uuid invoice_id FK
        text rule
        text severity "error|warning"
        text field
        text message
        bool resolved
    }
    corrections {
        int id PK
        uuid invoice_id FK
        text field
        text old_value
        text new_value
        text user
        timestamptz created_at
    }
    processing_events {
        int id PK
        uuid document_id FK
        text stage
        text status
        int duration_ms
        jsonb detail "llm usage, ocr pages, errors"
        timestamptz created_at
    }
    cross_checks {
        int id PK
        uuid run_id
        uuid invoice_a_id FK
        uuid invoice_b_id FK
        text match_key
        text field
        text a_value
        text b_value
        bool match
    }
```

## Indexes

| Index | Purpose |
|---|---|
| `pages USING GIN (tsv)` | keyword search (`websearch_to_tsquery`) |
| `pages USING hnsw (embedding vector_cosine_ops)` | semantic nearest-neighbour search |
| `invoices USING GIN (supplier_name gin_trgm_ops)`, `(invoice_number gin_trgm_ops)` | fast `ILIKE '%…%'` filters |
| `invoices(dedup_key)`, `documents(sha256)` | duplicate detection |
| `documents(status)`, `invoices(needs_review)`, `invoices(invoice_date)` | list filters, review queue |
| unique `pages(document_id, page_no)` | idempotent page writes on retry |

Money is stored as `NUMERIC(18,4)`, never float. Each invoice keeps the raw model output (`raw_extraction`) next to the normalized, human-correctable columns, so corrections never lose the original.
