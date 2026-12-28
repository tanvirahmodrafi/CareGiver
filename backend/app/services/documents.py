"""Document use cases: accept an upload, list, load results, re-queue, delete.

Queueing the background job is left to the caller, so this layer does not depend on Celery."""
from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.domain.pages import CorruptFileError, UnsupportedFileError
from app.infrastructure.db.models import DocStatus, Document, Invoice
from app.infrastructure.ingest.detect import ALLOWED_EXTENSIONS, MIME, sniff
from app.services.events import log_event

CHUNK = 1024 * 1024


@dataclass
class RejectedUpload:
    filename: str
    reason: str


def safe_name(name: str) -> str:
    name = Path(name or "upload").name  # drop any path components
    name = re.sub(r"[^\w.\- ()]+", "_", name).strip(" .")
    return (name or "upload")[:200]


async def store_upload(db: Session, filename: str | None, read: Callable[[int], Awaitable[bytes]]) -> Document | RejectedUpload:
    """Stream one upload to storage, check its type and size, and add its `documents` row (not committed).
    A corrupt file is stored as a failed document, so the user can see the reason."""
    s = get_settings()
    limit = s.max_upload_mb * 1024 * 1024
    fname = safe_name(filename)
    ext = Path(fname).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        return RejectedUpload(fname, f"Unsupported extension '{ext}'")
    doc_id = uuid.uuid4()
    dest = s.storage_dir / f"{doc_id}{ext}"
    h, size, head = hashlib.sha256(), 0, b""
    too_big = False
    with dest.open("wb") as out:
        while chunk := await read(CHUNK):
            size += len(chunk)
            if size > limit:
                too_big = True
                break
            if len(head) < 8192:
                head += chunk[: 8192 - len(head)]
            h.update(chunk)
            out.write(chunk)
    if too_big:
        dest.unlink(missing_ok=True)
        return RejectedUpload(fname, f"File exceeds {s.max_upload_mb} MB")
    kind, err = None, None
    try:
        kind, sub = sniff(head, fname)
    except UnsupportedFileError as e:
        dest.unlink(missing_ok=True)
        return RejectedUpload(fname, str(e))
    except CorruptFileError as e:
        err = f"CorruptFileError: {e}"
    sha = h.hexdigest()
    dup = db.scalar(select(Document.id).where(Document.sha256 == sha).limit(1))
    doc = Document(id=doc_id, filename=fname, storage_path=str(dest), sha256=sha, size_bytes=size,
                   file_type=kind or ext.lstrip("."), mime=MIME.get(sub, None) if kind else None,
                   duplicate_of=dup, status=DocStatus.failed if err else DocStatus.queued, error=err,
                   stage="upload")
    db.add(doc)
    db.flush()
    log_event(db, doc.id, "upload", "error" if err else "ok", size=size, sha256=sha, duplicate_of=str(dup) if dup else None)
    return doc


def review_summary(db: Session, doc: Document) -> tuple[int, bool]:
    """(number of invoices, whether any of them needs review)"""
    count = db.scalar(select(func.count()).select_from(Invoice).where(Invoice.document_id == doc.id)) or 0
    needs_review = bool(db.scalar(select(exists().where(Invoice.document_id == doc.id, Invoice.needs_review))))
    return count, needs_review


def find_documents(db: Session, *, status: DocStatus | None, needs_review: bool | None, q: str | None,
                   file_type: str | None, limit: int, offset: int) -> tuple[list[Document], int]:
    """One page of documents, newest first, and the total number that match."""
    stmt = select(Document)
    if status:
        stmt = stmt.where(Document.status == status)
    if file_type:
        stmt = stmt.where(Document.file_type == file_type)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(Document.filename.ilike(like) | exists().where(
            Invoice.document_id == Document.id,
            Invoice.invoice_number.ilike(like) | Invoice.supplier_name.ilike(like) | Invoice.customer_name.ilike(like)))
    if needs_review is not None:
        cond = exists().where(Invoice.document_id == Document.id, Invoice.needs_review)
        stmt = stmt.where(cond if needs_review else ~cond)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    docs = db.scalars(stmt.order_by(Document.created_at.desc()).limit(limit).offset(offset)).all()
    return list(docs), total


def document_invoices(db: Session, doc_id: uuid.UUID) -> list[Invoice]:
    return list(db.scalars(select(Invoice).where(Invoice.document_id == doc_id)
                           .options(selectinload(Invoice.line_items), selectinload(Invoice.issues), selectinload(Invoice.corrections))
                           .order_by(Invoice.page_start.nulls_last(), Invoice.created_at)).all())


def mark_queued(db: Session, doc: Document, **detail) -> None:
    """Reset a document so it can be processed again (not committed)."""
    doc.status, doc.error, doc.stage, doc.pages_done = DocStatus.queued, None, "queued", 0
    log_event(db, doc.id, "reprocess", "info", **detail)


def failed_documents(db: Session) -> list[Document]:
    return list(db.scalars(select(Document).where(Document.status == DocStatus.failed)).all())


def delete_document(db: Session, doc: Document) -> None:
    Path(doc.storage_path).unlink(missing_ok=True)
    db.delete(doc)
    db.commit()
