import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.schemas import CorrectionIn, InvoiceOut
from app.infrastructure.db.models import Invoice
from app.infrastructure.db.session import get_db
from app.services.invoices import apply_correction

router = APIRouter(tags=["documents"])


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
