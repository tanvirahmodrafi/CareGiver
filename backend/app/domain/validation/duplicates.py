import hashlib
import re
from decimal import Decimal

from app.domain.extraction.normalize import parse_amount


def _n(s) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def dedup_key(supplier: str | None, invoice_number: str | None, total) -> str | None:
    """Stable key for 'same invoice': normalised supplier + invoice number + total.
    Supplier spelling differs often (OCR, 'Ltd' vs 'Limited'), so we only keep its first 12 alnum chars."""
    if not invoice_number:
        return None
    t = parse_amount(total)
    tot = f"{t.quantize(Decimal('0.01'))}" if t is not None else ""
    raw = f"{_n(supplier)[:12]}|{_n(invoice_number)}|{tot}"
    return hashlib.sha256(raw.encode()).hexdigest()
