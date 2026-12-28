from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.schemas import CrossVerifyIn
from app.infrastructure.db.models import Document
from app.infrastructure.db.session import get_db
from app.services.crossverify import cross_verify_documents

router = APIRouter()


@router.post("/crossverify", tags=["crossverify"])
def cross_verify(body: CrossVerifyIn, db: Session = Depends(get_db)):
    """Compare invoices of two documents (PDF↔PDF or PDF↔Excel/CSV) field by field."""
    doc_a, doc_b = db.get(Document, body.document_a), db.get(Document, body.document_b)
    if not doc_a or not doc_b:
        raise HTTPException(404, "Document not found")
    return cross_verify_documents(db, doc_a, doc_b)
