"""Storage of the text read from each page or sheet, and reading progress."""
from __future__ import annotations

from sqlalchemy import delete, select, text, update
from sqlalchemy.orm import Session

from app.domain.pages import PageResult
from app.infrastructure.db.models import Document, Page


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


def increment_pages_done(db: Session, doc_id, n: int) -> None:
    db.execute(update(Document).where(Document.id == doc_id).values(pages_done=Document.pages_done + n))
