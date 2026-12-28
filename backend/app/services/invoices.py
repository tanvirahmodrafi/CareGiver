"""Invoice use cases: save extracted invoices, (re)validate, apply human corrections."""
from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.domain.extraction.normalize import parse_amount, parse_date
from app.domain.extraction.schema import ExtractionResult
from app.domain.validation.duplicates import dedup_key
from app.domain.validation.rules import Issue, needs_review, validate_invoice
from app.infrastructure.db.models import Correction, DocStatus, Document, Invoice, LineItem, ValidationIssue

EDITABLE_FIELDS = ["invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency"]


def _dec(v) -> Decimal | None:
    return parse_amount(v)


def invoice_to_dict(inv: Invoice) -> dict:
    return {
        "invoice_number": inv.invoice_number,
        "invoice_date": inv.invoice_date.isoformat() if inv.invoice_date else None,
        "supplier_name": inv.supplier_name,
        "customer_name": inv.customer_name,
        "subtotal": str(inv.subtotal) if inv.subtotal is not None else None,
        "tax": str(inv.tax) if inv.tax is not None else None,
        "total": str(inv.total) if inv.total is not None else None,
        "currency": inv.currency,
        "line_items": [{"description": li.description, "quantity": str(li.quantity) if li.quantity is not None else None,
                        "unit_price": str(li.unit_price) if li.unit_price is not None else None,
                        "amount": str(li.amount) if li.amount is not None else None} for li in inv.line_items],
    }


def revalidate(db: Session, inv: Invoice) -> list[ValidationIssue]:
    """(Re)run validation + duplicate detection for one invoice; replaces unresolved issues."""
    data = invoice_to_dict(inv)
    conf = dict(inv.field_confidence or {})
    # a human-corrected field is trusted
    for c in inv.corrections:
        conf[c.field] = 1.0
    issues = validate_invoice(data, data["line_items"], conf)
    inv.dedup_key = dedup_key(inv.supplier_name, inv.invoice_number, inv.total)
    if inv.dedup_key:
        dup = db.execute(
            select(Invoice.id, Invoice.document_id, Document.filename).join(Document)
            .where(Invoice.dedup_key == inv.dedup_key, Invoice.id != inv.id).limit(1)
        ).first()
        if dup:
            issues.append(Issue("duplicate_invoice", "error", "invoice_number",
                                f"Duplicate of invoice {dup.id} in document '{dup.filename}'"))
    db.execute(delete(ValidationIssue).where(ValidationIssue.invoice_id == inv.id))
    rows = [ValidationIssue(invoice_id=inv.id, **i.as_dict()) for i in issues]
    db.add_all(rows)
    inv.needs_review = needs_review(issues) and not inv.reviewed
    db.flush()
    return rows


def save_invoices(db: Session, doc: Document, result: ExtractionResult) -> list[Invoice]:
    db.execute(delete(Invoice).where(Invoice.document_id == doc.id))
    db.flush()
    saved = []
    for out in result.invoices:
        d, amb = parse_date(out.invoice_date)
        conf = out.confidence.model_dump()
        if amb:
            conf["invoice_date"] = min(conf.get("invoice_date", 1), 0.5)
        inv = Invoice(
            id=uuid.uuid4(), document_id=doc.id,
            page_start=out.page_start, page_end=out.page_end,
            source_ref=(f"pages {out.page_start}-{out.page_end}" if out.page_start and out.page_end and out.page_start != out.page_end
                        else (f"page {out.page_start}" if out.page_start else None)),
            invoice_number=(out.invoice_number or None), invoice_date=d,
            supplier_name=out.supplier_name, customer_name=out.customer_name,
            subtotal=_dec(out.subtotal), tax=_dec(out.tax), total=_dec(out.total),
            currency=(out.currency or None) and out.currency.upper()[:8],
            field_confidence=conf, evidence=out.evidence.model_dump(),
            raw_extraction=out.model_dump(mode="json"),
        )
        inv.line_items = [LineItem(position=i, description=li.description, quantity=_dec(li.quantity),
                                   unit_price=_dec(li.unit_price), amount=_dec(li.amount))
                          for i, li in enumerate(out.line_items)]
        db.add(inv)
        db.flush()
        revalidate(db, inv)
        saved.append(inv)
    return saved


def apply_correction(db: Session, inv: Invoice, changes: dict, user: str | None, line_items: list[dict] | None = None,
                     mark_reviewed: bool = False) -> Invoice:
    for field, new in changes.items():
        if field not in EDITABLE_FIELDS:
            raise ValueError(f"Field '{field}' is not editable")
        old = getattr(inv, field)
        if field == "invoice_date":
            d, _ = parse_date(new) if new else (None, False)
            if new and d is None:
                raise ValueError(f"Invalid date: {new!r}")
            new_val = d
        elif field in ("subtotal", "tax", "total"):
            new_val = parse_amount(new) if new not in (None, "") else None
            if new not in (None, "") and new_val is None:
                raise ValueError(f"Invalid amount for {field}: {new!r}")
        elif field == "currency":
            new_val = new.strip().upper() if new else None
        else:
            new_val = new.strip() if isinstance(new, str) and new.strip() else None
        if str(old) != str(new_val):
            setattr(inv, field, new_val)
            inv.corrections.append(Correction(field=field, old_value=None if old is None else str(old),
                                              new_value=None if new_val is None else str(new_val), user=user))
            fc = dict(inv.field_confidence or {})
            fc[field] = 1.0
            inv.field_confidence = fc
    if line_items is not None:
        old_li = [(li.description, str(li.amount)) for li in inv.line_items]
        inv.line_items.clear()
        db.flush()
        for i, li in enumerate(line_items):
            inv.line_items.append(LineItem(position=i, description=li.get("description"), quantity=_dec(li.get("quantity")),
                                           unit_price=_dec(li.get("unit_price")), amount=_dec(li.get("amount"))))
        inv.corrections.append(Correction(field="line_items", old_value=str(old_li)[:2000],
                                          new_value=str([(l.get("description"), l.get("amount")) for l in line_items])[:2000], user=user))
    if mark_reviewed:
        inv.reviewed = True
    db.flush()
    revalidate(db, inv)
    refresh_document_status(db, inv.document)
    return inv


def refresh_document_status(db: Session, doc: Document) -> None:
    if doc.status in (DocStatus.failed, DocStatus.queued, DocStatus.processing):
        return
    invs = db.scalars(select(Invoice).where(Invoice.document_id == doc.id)).all()
    if not invs:
        doc.status = DocStatus.needs_review
    elif all(i.reviewed for i in invs) and not any(i.needs_review for i in invs):
        doc.status = DocStatus.approved
    elif any(i.needs_review for i in invs):
        doc.status = DocStatus.needs_review
    else:
        doc.status = DocStatus.extracted


def list_review_queue(db: Session, limit: int, offset: int) -> list[dict]:
    """Invoices waiting for a human, newest first, with the reasons."""
    stmt = (select(Invoice, Document.filename).join(Document).where(Invoice.needs_review)
            .order_by(Invoice.created_at.desc()).limit(limit).offset(offset))
    rows = db.execute(stmt).all()
    return [{"invoice_id": str(i.id), "document_id": str(i.document_id), "filename": fn, "invoice_number": i.invoice_number,
             "supplier_name": i.supplier_name, "total": str(i.total) if i.total is not None else None, "currency": i.currency,
             "issues": [{"rule": x.rule, "severity": x.severity, "field": x.field, "message": x.message} for x in i.issues]}
            for i, fn in rows]
