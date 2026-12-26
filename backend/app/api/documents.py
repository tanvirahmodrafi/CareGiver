import hashlib
import re
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session, selectinload

from app.api.schemas import (CorrectionIn, DocumentDetail, DocumentResults, DocumentSummary, InvoiceOut, PageOut,
                             UploadRejected, UploadResponse)
from app.config import get_settings
from app.db.models import DocStatus, Document, Invoice
from app.db.session import get_db
from app.ingest.detect import ALLOWED_EXTENSIONS, MIME, sniff
from app.ingest.types import CorruptFileError, UnsupportedFileError
from app.services import apply_correction, log_event
from app.worker.tasks import process_document

router = APIRouter(tags=["documents"])
CHUNK = 1024 * 1024


def safe_name(name: str) -> str:
    name = Path(name or "upload").name  # drop any path components
    name = re.sub(r"[^\w.\- ()]+", "_", name).strip(" .")
    return (name or "upload")[:200]


def summarize(db: Session, doc: Document) -> DocumentSummary:
    s = DocumentSummary.model_validate(doc)
    s.invoice_count = db.scalar(select(func.count()).select_from(Invoice).where(Invoice.document_id == doc.id)) or 0
    s.needs_review = bool(db.scalar(select(exists().where(Invoice.document_id == doc.id, Invoice.needs_review))))
    return s


def enqueue(doc_id) -> None:
    process_document.delay(str(doc_id))


@router.post("/documents", response_model=UploadResponse, status_code=202)
async def upload_documents(request: Request, files: list[UploadFile] = File(...), db: Session = Depends(get_db)):
    s = get_settings()
    if len(files) > s.max_files_per_request:
        raise HTTPException(413, f"At most {s.max_files_per_request} files per request")
    limit = s.max_upload_mb * 1024 * 1024
    accepted, rejected, to_queue = [], [], []
    for uf in files:
        fname = safe_name(uf.filename)
        ext = Path(fname).suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            rejected.append(UploadRejected(filename=fname, reason=f"Unsupported extension '{ext}'"))
            continue
        doc_id = uuid.uuid4()
        dest = s.storage_dir / f"{doc_id}{ext}"
        h, size, head = hashlib.sha256(), 0, b""
        too_big = False
        with dest.open("wb") as out:
            while chunk := await uf.read(CHUNK):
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
            rejected.append(UploadRejected(filename=fname, reason=f"File exceeds {s.max_upload_mb} MB"))
            continue
        kind, err = None, None
        try:
            kind, sub = sniff(head, fname)
        except UnsupportedFileError as e:
            dest.unlink(missing_ok=True)
            rejected.append(UploadRejected(filename=fname, reason=str(e)))
            continue
        except CorruptFileError as e:
            err = f"CorruptFileError: {e}"
        sha = h.hexdigest()
        dup = db.scalar(select(Document.id).where(Document.sha256 == sha).limit(1))
        doc = Document(id=doc_id, filename=fname, storage_path=str(dest), sha256=sha, size_bytes=size,
                       file_type=kind or ext.lstrip("."), mime=MIME.get(sub if kind else "", None) if kind else None,
                       duplicate_of=dup, status=DocStatus.failed if err else DocStatus.queued, error=err,
                       stage="upload")
        db.add(doc)
        db.flush()
        log_event(db, doc.id, "upload", "error" if err else "ok", size=size, sha256=sha, duplicate_of=str(dup) if dup else None)
        if not err:
            to_queue.append(doc.id)
        accepted.append(doc)
    db.commit()
    for d in to_queue:
        enqueue(d)
    out = []
    for d in accepted:
        db.refresh(d)
        out.append(summarize(db, d))
    return UploadResponse(accepted=out, rejected=rejected)


@router.get("/documents")
def list_documents(status: DocStatus | None = None, needs_review: bool | None = None, q: str | None = None,
                   file_type: str | None = None, limit: int = Query(50, le=200), offset: int = 0, db: Session = Depends(get_db)):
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
    return {"items": [summarize(db, d) for d in docs], "total": total, "limit": limit, "offset": offset}


def _get_doc(db: Session, doc_id: uuid.UUID) -> Document:
    doc = db.get(Document, doc_id)
    if not doc:
        raise HTTPException(404, "Document not found")
    return doc


@router.get("/documents/{doc_id}", response_model=DocumentDetail)
def get_document(doc_id: uuid.UUID, db: Session = Depends(get_db)):
    doc = _get_doc(db, doc_id)
    d = DocumentDetail.model_validate({**summarize(db, doc).model_dump(), "events": doc.events})
    return d


@router.get("/documents/{doc_id}/status")
def get_status(doc_id: uuid.UUID, db: Session = Depends(get_db)):
    doc = _get_doc(db, doc_id)
    return {"id": doc.id, "status": doc.status, "stage": doc.stage, "progress": doc.progress, "pages_done": doc.pages_done,
            "page_count": doc.page_count, "error": doc.error}


@router.get("/documents/{doc_id}/results", response_model=DocumentResults)
def get_results(doc_id: uuid.UUID, db: Session = Depends(get_db)):
    doc = _get_doc(db, doc_id)
    invs = db.scalars(select(Invoice).where(Invoice.document_id == doc_id)
                      .options(selectinload(Invoice.line_items), selectinload(Invoice.issues), selectinload(Invoice.corrections))
                      .order_by(Invoice.page_start.nulls_last(), Invoice.created_at)).all()
    return DocumentResults(document=summarize(db, doc), invoices=[InvoiceOut.model_validate(i) for i in invs])


@router.get("/documents/{doc_id}/pages", response_model=list[PageOut])
def get_pages(doc_id: uuid.UUID, start: int = 1, limit: int = Query(20, le=100), db: Session = Depends(get_db)):
    doc = _get_doc(db, doc_id)
    return [p for p in doc.pages if p.page_no >= start][:limit]


@router.get("/documents/{doc_id}/file")
def get_file(doc_id: uuid.UUID, db: Session = Depends(get_db)):
    doc = _get_doc(db, doc_id)
    path = Path(doc.storage_path)
    if not path.exists():
        raise HTTPException(404, "File missing from storage")
    media = doc.mime if doc.file_type in ("pdf", "image") and doc.mime else "application/octet-stream"
    disp = "inline" if media != "application/octet-stream" else "attachment"
    headers = {"X-Content-Type-Options": "nosniff"}
    if doc.file_type != "pdf":  # CSP sandbox would disable the browser's built-in PDF viewer
        headers["Content-Security-Policy"] = "sandbox"
    return FileResponse(path, media_type=media, filename=doc.filename, content_disposition_type=disp, headers=headers)


@router.post("/documents/{doc_id}/reprocess", response_model=DocumentSummary, status_code=202)
def reprocess(doc_id: uuid.UUID, db: Session = Depends(get_db)):
    doc = _get_doc(db, doc_id)
    if doc.status in (DocStatus.processing,):
        raise HTTPException(409, "Document is already processing")
    doc.status, doc.error, doc.stage, doc.pages_done = DocStatus.queued, None, "queued", 0
    log_event(db, doc.id, "reprocess", "info")
    db.commit()
    enqueue(doc.id)
    db.refresh(doc)
    return summarize(db, doc)


@router.post("/documents/reprocess-failed")
def reprocess_failed(db: Session = Depends(get_db)):
    docs = db.scalars(select(Document).where(Document.status == DocStatus.failed)).all()
    for d in docs:
        d.status, d.error, d.stage, d.pages_done = DocStatus.queued, None, "queued", 0
        log_event(db, d.id, "reprocess", "info", bulk=True)
    db.commit()
    for d in docs:
        enqueue(d.id)
    return {"requeued": [str(d.id) for d in docs]}


@router.delete("/documents/{doc_id}", status_code=204)
def delete_document(doc_id: uuid.UUID, db: Session = Depends(get_db)):
    doc = _get_doc(db, doc_id)
    Path(doc.storage_path).unlink(missing_ok=True)
    db.delete(doc)
    db.commit()


@router.get("/invoices/{invoice_id}", response_model=InvoiceOut, tags=["invoices"])
def get_invoice(invoice_id: uuid.UUID, db: Session = Depends(get_db)):
    inv = db.get(Invoice, invoice_id)
    if not inv:
        raise HTTPException(404, "Invoice not found")
    return inv


@router.patch("/invoices/{invoice_id}", response_model=InvoiceOut, tags=["invoices"])
def correct_invoice(invoice_id: uuid.UUID, body: CorrectionIn, db: Session = Depends(get_db)):
    inv = db.get(Invoice, invoice_id)
    if not inv:
        raise HTTPException(404, "Invoice not found")
    try:
        apply_correction(db, inv, body.fields, body.user,
                         [li.model_dump() for li in body.line_items] if body.line_items is not None else None,
                         mark_reviewed=body.mark_reviewed)
    except ValueError as e:
        db.rollback()
        raise HTTPException(422, str(e))
    db.commit()
    db.refresh(inv)
    return inv
