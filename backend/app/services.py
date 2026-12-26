"""Persistence + business operations shared by the worker and the API."""
from __future__ import annotations

import time
import uuid
from contextlib import contextmanager
from decimal import Decimal

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session

from app.db.models import Correction, DocStatus, Document, Invoice, LineItem, Page, ProcessingEvent, ValidationIssue
from app.extract.normalize import parse_amount, parse_date
from app.extract.schema import ExtractionResult, InvoiceOut
from app.ingest.types import PageResult
from app.validate.duplicates import dedup_key
from app.validate.rules import needs_review, validate_invoice

EDITABLE_FIELDS = ["invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency"]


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


def save_pages(db: Session, doc_id, pages: list[PageResult]) -> None:
    if not pages:
        return
    nos = [p.page_no for p in pages]
    db.execute(delete(Page).where(Page.document_id == doc_id, Page.page_no.in_(nos)))
    db.add_all([Page(document_id=doc_id, page_no=p.page_no, label=p.label, text=p.text.replace("\x00", ""),
                     ocr_used=p.ocr_used, ocr_confidence=p.ocr_confidence, tables=p.tables) for p in pages])
    db.flush()
    db.execute(text("UPDATE pages SET tsv = to_tsvector('english', coalesce(label,'') || ' ' || text) "
                    "WHERE document_id = :d AND page_no = ANY(:n)"), {"d": doc_id, "n": nos})


def load_pages(db: Session, doc_id) -> list[PageResult]:
    rows = db.scalars(select(Page).where(Page.document_id == doc_id).order_by(Page.page_no)).all()
    out = []
    for r in rows:
        meta = {"columns": list(r.tables[0].keys())} if r.tables else {}
        out.append(PageResult(page_no=r.page_no, text=r.text, ocr_used=r.ocr_used, ocr_confidence=r.ocr_confidence,
                              label=r.label, tables=r.tables, meta=meta))
    return out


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
            from app.validate.rules import Issue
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


def increment_pages_done(db: Session, doc_id, n: int) -> None:
    db.execute(update(Document).where(Document.id == doc_id).values(pages_done=Document.pages_done + n))
