"""Background pipeline.

process_document ─┬─ small file / non-PDF ─> read inline ──────────────────────┐
                  └─ large PDF ─> chord( read_page_batch × N  [queue: ocr] ) ──┴─> finalize_document
finalize_document: extract (LLM via OpenRouter / rules / column-map) → validate → dedupe → embed → status
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

from celery import chord
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from app.core.config import get_settings
from app.domain.pages import IngestError
from app.infrastructure.db.models import DocStatus, Document, Page
from app.infrastructure.db.session import session_scope
from app.infrastructure.embeddings import embed
from app.infrastructure.ingest import read_all
from app.infrastructure.ingest.detect import detect_file
from app.infrastructure.ingest.pdf import page_count, read_pages
from app.infrastructure.llm.openrouter import LLMAPIError, LLMTransientError, LLMUnavailable
from app.services.events import log_event, timed
from app.services.extraction import extract_document
from app.services.invoices import refresh_document_status, save_invoices
from app.services.pages import increment_pages_done, load_pages, save_pages
from app.worker.celery_app import celery_app

log = logging.getLogger(__name__)
TRANSIENT = (OperationalError, LLMTransientError)


def _fail(doc_id, msg: str, stage: str):
    with session_scope() as db:
        doc = db.get(Document, doc_id)
        if doc:
            doc.status, doc.error, doc.stage = DocStatus.failed, msg[:2000], stage
            log_event(db, doc_id, stage, "error", error=msg[:500])


@celery_app.task(bind=True, max_retries=3, name="app.worker.tasks.process_document")
def process_document(self, doc_id: str):
    s = get_settings()
    try:
        with session_scope() as db:
            doc = db.get(Document, doc_id)
            if doc is None:
                return
            doc.status, doc.stage, doc.error = DocStatus.processing, "reading", None
            doc.attempts += 1
            doc.pages_done = 0
            doc.meta = {**(doc.meta or {}), "started_at": datetime.now(timezone.utc).isoformat(), "t0": time.time()}
            path, kind = doc.storage_path, doc.file_type
            db.execute(Page.__table__.delete().where(Page.document_id == doc.id))
            log_event(db, doc.id, "start", "info", attempt=doc.attempts, file_type=kind)

        kind, _ = detect_file(path)  # re-check content (also catches files corrupted on disk)

        if kind == "pdf":
            n = page_count(path)
            with session_scope() as db:
                db.get(Document, doc_id).page_count = n
            if n > s.page_batch_size and not s.celery_eager:
                batches = [(a, min(a + s.page_batch_size - 1, n)) for a in range(1, n + 1, s.page_batch_size)]
                with session_scope() as db:
                    log_event(db, doc_id, "fanout", "info", batches=len(batches), pages=n)
                chord(read_page_batch.s(doc_id, a, b) for a, b in batches)(finalize_document.si(doc_id))
                return
            read_page_batch.run(doc_id, 1, n)
        else:
            with session_scope() as db:
                with timed(db, doc_id, "read", file_type=kind):
                    pages = read_all(path, kind)
                doc = db.get(Document, doc_id)
                doc.page_count = len(pages)
                save_pages(db, doc_id, pages)
                doc.pages_done = len(pages)
        finalize_document.run(doc_id)
    except IngestError as e:
        _fail(doc_id, f"{type(e).__name__}: {e}", "reading")
    except TRANSIENT as e:
        _retry_or_fail(self, doc_id, e, "reading")
    except Exception as e:
        log.exception("process_document failed")
        _fail(doc_id, f"Unexpected error: {e}", "reading")


def _retry_or_fail(task, doc_id, exc, stage):
    if task.request.retries < task.max_retries and not get_settings().celery_eager:
        with session_scope() as db:
            log_event(db, doc_id, stage, "info", retry=task.request.retries + 1, error=str(exc)[:300])
        raise task.retry(exc=exc, countdown=min(60, 5 * 2 ** task.request.retries))
    _fail(doc_id, f"{type(exc).__name__}: {exc}", stage)


@celery_app.task(bind=True, max_retries=3, name="app.worker.tasks.read_page_batch")
def read_page_batch(self, doc_id: str, start: int, end: int):
    with session_scope() as db:
        path = db.get(Document, doc_id).storage_path
    t0 = time.perf_counter()
    try:
        pages = read_pages(path, start, end)
    except Exception as e:  # never break the chord: finalize must still run and report
        log.exception("batch %s-%s failed", start, end)
        with session_scope() as db:
            log_event(db, doc_id, "read_batch", "error", pages=f"{start}-{end}", error=str(e)[:500])
        return 0
    with session_scope() as db:
        save_pages(db, doc_id, pages)
        increment_pages_done(db, doc_id, len(pages))
        log_event(db, doc_id, "read_batch", "ok", int((time.perf_counter() - t0) * 1000), pages=f"{start}-{end}",
                  ocr_pages=sum(p.ocr_used for p in pages), page_errors=[p.page_no for p in pages if p.error])
    return len(pages)


@celery_app.task(bind=True, max_retries=3, name="app.worker.tasks.finalize_document")
def finalize_document(self, doc_id: str):
    try:
        with session_scope() as db:
            doc = db.get(Document, doc_id)
            doc.stage = "extracting"
            kind = doc.file_type
            pages = load_pages(db, doc_id)
        if not any(p.text.strip() for p in pages):
            _fail(doc_id, "No readable text found in document (blank or unreadable scan)", "extracting")
            return

        t0 = time.perf_counter()
        result, extractor, usage = extract_document(pages, kind)
        ext_ms = int((time.perf_counter() - t0) * 1000)

        with session_scope() as db:
            doc = db.get(Document, doc_id)
            log_event(db, doc_id, "extract", "ok", ext_ms, extractor=extractor, invoices=len(result.invoices), llm_usage=usage)
            doc.extractor = extractor
            doc.stage = "validating"
            with timed(db, doc_id, "validate"):
                invs = save_invoices(db, doc, result)
            doc.stage = "indexing"

        with session_scope() as db:
            with timed(db, doc_id, "embed"):
                rows = db.scalars(select(Page).where(Page.document_id == doc_id).order_by(Page.page_no)).all()
                vecs = embed([r.text for r in rows])
                if vecs:
                    for r, v in zip(rows, vecs):
                        r.embedding = v

        with session_scope() as db:
            doc = db.get(Document, doc_id)
            doc.status = DocStatus.extracted
            doc.stage = "done"
            refresh_document_status(db, doc)
            t_start = (doc.meta or {}).get("t0")
            if t_start:
                doc.processing_ms = int((time.time() - t_start) * 1000)
            if not invs:
                doc.error = "No invoice or receipt detected in this document"
            log_event(db, doc_id, "done", "ok", doc.processing_ms, final_status=doc.status.value, invoices=len(invs))
    except TRANSIENT as e:
        _retry_or_fail(self, doc_id, e, "extracting")
    except LLMUnavailable as e:
        _fail(doc_id, str(e), "extracting")
    except LLMAPIError as e:
        _fail(doc_id, str(e), "extracting")
    except Exception as e:
        log.exception("finalize_document failed")
        _fail(doc_id, f"Unexpected error: {e}", "extracting")
