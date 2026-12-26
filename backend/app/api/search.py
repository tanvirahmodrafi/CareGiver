import uuid
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.schemas import CrossVerifyIn, SearchHit
from app.db.models import CrossCheck, Document, Invoice
from app.db.session import get_db
from app.search import search as run_search
from app.services import invoice_to_dict
from app.validate.crossverify import compare, match_invoices

router = APIRouter()


@router.get("/search", response_model=list[SearchHit], tags=["search"])
def search(q: str = Query(..., min_length=1, max_length=500), mode: Literal["keyword", "semantic", "hybrid"] = "hybrid",
           limit: int = Query(20, le=100), status: str | None = None, supplier: str | None = None,
           invoice_number: str | None = None, date_from: date | None = None, date_to: date | None = None,
           min_total: float | None = None, max_total: float | None = None, needs_review: bool | None = None,
           file_type: str | None = None, db: Session = Depends(get_db)):
    hits = run_search(db, q, mode, limit, status=status, supplier=supplier, invoice_number=invoice_number,
                      date_from=date_from, date_to=date_to, min_total=min_total, max_total=max_total,
                      needs_review=needs_review, file_type=file_type)
    out = []
    for h in hits:
        doc = db.get(Document, h["document_id"])
        invs = db.scalars(select(Invoice).where(Invoice.document_id == doc.id).limit(5)).all()
        out.append(SearchHit(document_id=doc.id, filename=doc.filename, page_no=h["page_no"], score=float(h["score"]),
                             snippet=h["snippet"] or "", match=h["match"], status=doc.status.value,
                             invoices=[{"id": str(i.id), "invoice_number": i.invoice_number, "supplier_name": i.supplier_name,
                                        "total": str(i.total) if i.total is not None else None, "currency": i.currency}
                                       for i in invs]))
    return out


@router.get("/review-queue", tags=["review"])
def review_queue(limit: int = Query(50, le=200), offset: int = 0, db: Session = Depends(get_db)):
    stmt = (select(Invoice, Document.filename).join(Document).where(Invoice.needs_review)
            .order_by(Invoice.created_at.desc()).limit(limit).offset(offset))
    rows = db.execute(stmt).all()
    return [{"invoice_id": str(i.id), "document_id": str(i.document_id), "filename": fn, "invoice_number": i.invoice_number,
             "supplier_name": i.supplier_name, "total": str(i.total) if i.total is not None else None, "currency": i.currency,
             "issues": [{"rule": x.rule, "severity": x.severity, "field": x.field, "message": x.message} for x in i.issues]}
            for i, fn in rows]


@router.post("/crossverify", tags=["crossverify"])
def cross_verify(body: CrossVerifyIn, db: Session = Depends(get_db)):
    """Compare invoices of two documents (PDF↔PDF or PDF↔Excel/CSV) field by field."""
    da, dbb = db.get(Document, body.document_a), db.get(Document, body.document_b)
    if not da or not dbb:
        raise HTTPException(404, "Document not found")
    ia = db.scalars(select(Invoice).where(Invoice.document_id == da.id)).all()
    ib = db.scalars(select(Invoice).where(Invoice.document_id == dbb.id)).all()
    a_dicts = [{**invoice_to_dict(i), "_id": i.id} for i in ia]
    b_dicts = [{**invoice_to_dict(i), "_id": i.id} for i in ib]
    run_id = uuid.uuid4()
    results, matched_b = [], set()
    for a, b in match_invoices(a_dicts, b_dicts):
        if b is None:
            results.append({"invoice_number": a["invoice_number"], "a_invoice_id": str(a["_id"]), "b_invoice_id": None,
                            "status": "missing_in_b", "fields": []})
            db.add(CrossCheck(run_id=run_id, invoice_a_id=a["_id"], invoice_b_id=None, match_key=a["invoice_number"],
                              field="presence", a_value="present", b_value=None, match=False))
            continue
        matched_b.add(b["_id"])
        diffs = compare(a, b)
        for d in diffs:
            db.add(CrossCheck(run_id=run_id, invoice_a_id=a["_id"], invoice_b_id=b["_id"], match_key=a["invoice_number"],
                              field=d.field, a_value=None if d.a is None else str(d.a), b_value=None if d.b is None else str(d.b),
                              match=d.match))
        results.append({"invoice_number": a["invoice_number"], "a_invoice_id": str(a["_id"]), "b_invoice_id": str(b["_id"]),
                        "status": "match" if all(d.match for d in diffs) else "mismatch",
                        "fields": [{"field": d.field, "a": d.a, "b": d.b, "match": d.match} for d in diffs]})
    for b in b_dicts:
        if b["_id"] not in matched_b:
            results.append({"invoice_number": b["invoice_number"], "a_invoice_id": None, "b_invoice_id": str(b["_id"]),
                            "status": "missing_in_a", "fields": []})
    db.commit()
    summary = {k: sum(r["status"] == k for r in results) for k in ("match", "mismatch", "missing_in_a", "missing_in_b")}
    return {"run_id": str(run_id), "document_a": da.filename, "document_b": dbb.filename, "summary": summary, "results": results}
