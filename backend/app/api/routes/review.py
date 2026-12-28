from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.infrastructure.db.session import get_db
from app.services.invoices import list_review_queue

router = APIRouter()


@router.get("/review-queue", tags=["review"])
def review_queue(limit: int = Query(50, le=200), offset: int = 0, db: Session = Depends(get_db)):
    return list_review_queue(db, limit, offset)
