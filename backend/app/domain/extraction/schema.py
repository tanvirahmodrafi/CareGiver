"""Extraction output schema (shared by the LLM's JSON-schema output and the rule-based extractor)."""
from __future__ import annotations

from pydantic import BaseModel, Field

FIELDS = ["invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency"]


class LineItemOut(BaseModel):
    description: str | None = Field(None, description="Item description exactly as written")
    quantity: float | None = None
    unit_price: float | None = None
    amount: float | None = Field(None, description="Line total as printed")


class FieldConfidence(BaseModel):
    """0.0-1.0 confidence per field. Use 0 when the value is null."""
    invoice_number: float = 0
    invoice_date: float = 0
    supplier_name: float = 0
    customer_name: float = 0
    subtotal: float = 0
    tax: float = 0
    total: float = 0
    currency: float = 0
    line_items: float = 0


class FieldEvidence(BaseModel):
    """Short verbatim snippet (<= 80 chars) from the document that supports each value, or null."""
    invoice_number: str | None = None
    invoice_date: str | None = None
    supplier_name: str | None = None
    customer_name: str | None = None
    subtotal: str | None = None
    tax: str | None = None
    total: str | None = None
    currency: str | None = None


class InvoiceOut(BaseModel):
    page_start: int | None = Field(None, description="First page number of this invoice (from PAGE markers)")
    page_end: int | None = None
    invoice_number: str | None = None
    invoice_date: str | None = Field(None, description="ISO 8601 YYYY-MM-DD, only if a date is printed")
    supplier_name: str | None = Field(None, description="Seller / vendor issuing the invoice")
    customer_name: str | None = Field(None, description="Buyer / bill-to party")
    subtotal: float | None = None
    tax: float | None = Field(None, description="Total tax / VAT / GST amount")
    total: float | None = Field(None, description="Grand total / amount due")
    currency: str | None = Field(None, description="ISO 4217 code, e.g. USD, EUR, GBP, BDT")
    line_items: list[LineItemOut] = Field(default_factory=list)
    confidence: FieldConfidence = Field(default_factory=FieldConfidence)
    evidence: FieldEvidence = Field(default_factory=FieldEvidence)
    uncertain_notes: str | None = Field(None, description="Anything ambiguous, illegible, or contradictory")


class ExtractionResult(BaseModel):
    is_invoice_document: bool = Field(True, description="False if the text contains no invoice or receipt")
    invoices: list[InvoiceOut] = Field(default_factory=list)
