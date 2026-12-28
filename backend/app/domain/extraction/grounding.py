"""Anti-hallucination check: every extracted value must be found in the source text."""
from __future__ import annotations

import re

from app.domain.extraction.normalize import norm_text
from app.domain.extraction.schema import FIELDS, InvoiceOut


def _digits(s: str) -> str:
    return re.sub(r"[^\d]", "", s or "")


def grounding_check(inv: InvoiceOut, source_text: str) -> list[str]:
    """Verify that each extracted value can be found in the source. Returns ungrounded field names
    and lowers their confidence. Catches values the model may have invented or computed."""
    src = norm_text(source_text)
    src_digits = _digits(source_text)
    bad = []
    for f in FIELDS:
        v = getattr(inv, f)
        if v is None:
            continue
        ok = True
        if f in ("subtotal", "tax", "total"):
            # the number's digits (e.g. 1375.00 -> 137500 or 1375) must appear in the text
            dv = f"{abs(v):.2f}"
            ok = _digits(dv) in src_digits or _digits(dv.rstrip("0").rstrip(".")) in src_digits
        elif f in ("invoice_number", "supplier_name", "customer_name"):
            ok = norm_text(str(v)) in src or norm_text(str(v)).replace(" ", "") in src.replace(" ", "")
        elif f == "invoice_date":
            ev = getattr(inv.evidence, f)
            ok = bool(ev) and norm_text(ev) in src
        if not ok:
            bad.append(f)
            setattr(inv.confidence, f, min(getattr(inv.confidence, f), 0.3))
    if bad:
        note = f"Values not found verbatim in source: {', '.join(bad)}"
        inv.uncertain_notes = f"{inv.uncertain_notes}; {note}" if inv.uncertain_notes else note
    return bad
