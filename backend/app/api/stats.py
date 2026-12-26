from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Document, Invoice, ValidationIssue
from app.db.session import get_db

router = APIRouter(tags=["stats"])


@router.get("/stats")
def stats(db: Session = Depends(get_db)):
    by_status = dict(db.execute(select(Document.status, func.count()).group_by(Document.status)).all())
    total = sum(by_status.values())
    by_status = {getattr(k, "value", k): v for k, v in by_status.items()}
    avg_ms = db.scalar(select(func.avg(Document.processing_ms)).where(Document.processing_ms.is_not(None)))
    p95 = db.scalar(select(func.percentile_cont(0.95).within_group(Document.processing_ms)).where(Document.processing_ms.is_not(None)))
    issues = dict(db.execute(select(ValidationIssue.rule, func.count()).group_by(ValidationIssue.rule)).all())
    return {
        "documents": total,
        "by_status": by_status,
        "failure_rate": round(by_status.get("failed", 0) / total, 4) if total else 0,
        "invoices": db.scalar(select(func.count()).select_from(Invoice)),
        "invoices_needing_review": db.scalar(select(func.count()).select_from(Invoice).where(Invoice.needs_review)),
        "avg_processing_ms": round(avg_ms) if avg_ms else None,
        "p95_processing_ms": round(p95) if p95 else None,
        "issues_by_rule": issues,
    }
