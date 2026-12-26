from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class EventOut(ORM):
    stage: str
    status: str
    duration_ms: int | None
    detail: dict
    created_at: datetime


class DocumentSummary(ORM):
    id: uuid.UUID
    filename: str
    file_type: str
    size_bytes: int
    status: str
    stage: str | None
    progress: float
    page_count: int | None
    pages_done: int
    error: str | None
    extractor: str | None
    attempts: int
    duplicate_of: uuid.UUID | None
    processing_ms: int | None
    created_at: datetime
    updated_at: datetime
    invoice_count: int = 0
    needs_review: bool = False


class LineItemOut(ORM):
    position: int
    description: str | None
    quantity: Decimal | None
    unit_price: Decimal | None
    amount: Decimal | None


class IssueOut(ORM):
    id: int
    rule: str
    severity: str
    field: str | None
    message: str


class CorrectionOut(ORM):
    field: str
    old_value: str | None
    new_value: str | None
    user: str | None
    created_at: datetime


class InvoiceOut(ORM):
    id: uuid.UUID
    document_id: uuid.UUID
    source_ref: str | None
    page_start: int | None
    page_end: int | None
    invoice_number: str | None
    invoice_date: date | None
    supplier_name: str | None
    customer_name: str | None
    subtotal: Decimal | None
    tax: Decimal | None
    total: Decimal | None
    currency: str | None
    field_confidence: dict
    evidence: dict
    needs_review: bool
    reviewed: bool
    line_items: list[LineItemOut]
    issues: list[IssueOut]
    corrections: list[CorrectionOut]


class PageOut(ORM):
    page_no: int
    label: str | None
    text: str
    ocr_used: bool
    ocr_confidence: float | None


class DocumentDetail(DocumentSummary):
    events: list[EventOut]


class DocumentResults(BaseModel):
    document: DocumentSummary
    invoices: list[InvoiceOut]


class UploadRejected(BaseModel):
    filename: str
    reason: str


class UploadResponse(BaseModel):
    accepted: list[DocumentSummary]
    rejected: list[UploadRejected]


class LineItemIn(BaseModel):
    description: str | None = None
    quantity: str | float | None = None
    unit_price: str | float | None = None
    amount: str | float | None = None


class CorrectionIn(BaseModel):
    fields: dict[str, str | float | None] = Field(default_factory=dict, description="field -> new value")
    line_items: list[LineItemIn] | None = None
    mark_reviewed: bool = False
    user: str | None = None


class SearchHit(BaseModel):
    document_id: uuid.UUID
    filename: str
    page_no: int
    score: float
    snippet: str
    match: str
    status: str
    invoices: list[dict]


class CrossVerifyIn(BaseModel):
    document_a: uuid.UUID
    document_b: uuid.UUID


class Page(BaseModel):
    items: list
    total: int
    limit: int
    offset: int
