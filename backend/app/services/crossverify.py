"""Cross-verification use case: compare the invoices of two documents and store every field check."""
from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.validation.crossverify import compare, match_invoices
from app.infrastructure.db.models import CrossCheck, Document, Invoice
from app.services.invoices import invoice_to_dict


def cross_verify_documents(db: Session, doc_a: Document, doc_b: Document) -> dict:
    ia = db.scalars(select(Invoice).where(Invoice.document_id == doc_a.id)).all()
    ib = db.scalars(select(Invoice).where(Invoice.document_id == doc_b.id)).all()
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
    return {"run_id": str(run_id), "document_a": doc_a.filename, "document_b": doc_b.filename, "summary": summary, "results": results}
