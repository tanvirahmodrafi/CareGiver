"""Processing history: one `processing_events` row per pipeline stage."""
from __future__ import annotations

import time
from contextlib import contextmanager

from sqlalchemy.orm import Session

from app.infrastructure.db.models import ProcessingEvent


def log_event(db: Session, doc_id, stage: str, status: str, duration_ms: int | None = None, **detail):
    db.add(ProcessingEvent(document_id=doc_id, stage=stage, status=status, duration_ms=duration_ms, detail=detail))


@contextmanager
def timed(db: Session, doc_id, stage: str, **detail):
    t0 = time.perf_counter()
    try:
        yield detail
    except Exception as e:
        log_event(db, doc_id, stage, "error", int((time.perf_counter() - t0) * 1000), error=str(e)[:500], **detail)
        raise
    log_event(db, doc_id, stage, "ok", int((time.perf_counter() - t0) * 1000), **detail)
