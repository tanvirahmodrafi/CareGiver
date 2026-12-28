import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api.schemas import (DocumentDetail, DocumentResults, DocumentSummary, InvoiceOut, PageOut, UploadRejected,
                             UploadResponse)
from app.core.config import get_settings
from app.infrastructure.db.models import DocStatus, Document
from app.infrastructure.db.session import get_db
from app.services import documents as service
from app.worker.tasks import process_document

router = APIRouter(tags=["documents"])


def summarize(db: Session, doc: Document) -> DocumentSummary:
    s = DocumentSummary.model_validate(doc)
    s.invoice_count, s.needs_review = service.review_summary(db, doc)
    return s


def enqueue(doc_id) -> None:
    process_document.delay(str(doc_id))


@router.post("/documents", response_model=UploadResponse, status_code=202)
async def upload_documents(request: Request, files: list[UploadFile] = File(...), db: Session = Depends(get_db)):
    s = get_settings()
    if len(files) > s.max_files_per_request:
        raise HTTPException(413, f"At most {s.max_files_per_request} files per request")
    accepted, rejected = [], []
    for uf in files:
        res = await service.store_upload(db, uf.filename, uf.read)
        if isinstance(res, service.RejectedUpload):
            rejected.append(UploadRejected(filename=res.filename, reason=res.reason))
        else:
            accepted.append(res)
    to_queue = [d.id for d in accepted if d.status == DocStatus.queued]
    db.commit()
    for doc_id in to_queue:
        enqueue(doc_id)
    out = []
    for d in accepted:
        db.refresh(d)
        out.append(summarize(db, d))
    return UploadResponse(accepted=out, rejected=rejected)


@router.get("/documents")
def list_documents(status: DocStatus | None = None, needs_review: bool | None = None, q: str | None = None,
                   file_type: str | None = None, limit: int = Query(50, le=200), offset: int = 0, db: Session = Depends(get_db)):
    docs, total = service.find_documents(db, status=status, needs_review=needs_review, q=q, file_type=file_type,
                                         limit=limit, offset=offset)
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
    invs = service.document_invoices(db, doc_id)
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
    service.mark_queued(db, doc)
    db.commit()
    enqueue(doc.id)
    db.refresh(doc)
    return summarize(db, doc)


@router.post("/documents/reprocess-failed")
def reprocess_failed(db: Session = Depends(get_db)):
    docs = service.failed_documents(db)
    for d in docs:
        service.mark_queued(db, d, bulk=True)
    db.commit()
    for d in docs:
        enqueue(d.id)
    return {"requeued": [str(d.id) for d in docs]}


@router.delete("/documents/{doc_id}", status_code=204)
def delete_document(doc_id: uuid.UUID, db: Session = Depends(get_db)):
    service.delete_document(db, _get_doc(db, doc_id))
