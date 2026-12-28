from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.schemas import SearchHit
from app.infrastructure.db.session import get_db
from app.services.search import search_documents

router = APIRouter()


@router.get("/search", response_model=list[SearchHit], tags=["search"])
def search(q: str = Query(..., min_length=1, max_length=500), mode: Literal["keyword", "semantic", "hybrid"] = "hybrid",
           limit: int = Query(20, le=100), status: str | None = None, supplier: str | None = None,
           invoice_number: str | None = None, date_from: date | None = None, date_to: date | None = None,
           min_total: float | None = None, max_total: float | None = None, needs_review: bool | None = None,
           file_type: str | None = None, db: Session = Depends(get_db)):
    return search_documents(db, q, mode, limit, status=status, supplier=supplier, invoice_number=invoice_number,
                            date_from=date_from, date_to=date_to, min_total=min_total, max_total=max_total,
                            needs_review=needs_review, file_type=file_type)
