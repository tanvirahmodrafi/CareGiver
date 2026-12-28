"""Rule-based mapping of spreadsheet columns to invoice fields.

Typical finance exports are either one row per invoice (header-level) or one row per line item with
the invoice number repeated. Both are handled deterministically: no LLM call needed, no hallucination
risk, and 100k-row sheets stay fast. Sheets whose headers cannot be mapped fall back to the LLM.
"""
from __future__ import annotations

import re
from collections import OrderedDict

from app.domain.extraction.normalize import normalize_currency, parse_amount, parse_date
from app.domain.extraction.schema import FieldConfidence, FieldEvidence, InvoiceOut, LineItemOut
from app.domain.pages import PageResult

SYNONYMS = {
    "invoice_number": ["invoice number", "invoice no", "invoice #", "invoice id", "inv no", "inv #", "invoice", "bill no", "document no", "doc no", "receipt no", "reference"],
    "invoice_date": ["invoice date", "date", "bill date", "issue date", "document date", "inv date"],
    "supplier_name": ["supplier", "supplier name", "vendor", "vendor name", "seller", "from", "payee"],
    "customer_name": ["customer", "customer name", "client", "buyer", "bill to", "sold to"],
    "subtotal": ["subtotal", "sub total", "net amount", "net", "amount excl tax", "amount before tax"],
    "tax": ["tax", "vat", "gst", "tax amount", "vat amount", "sales tax"],
    "total": ["total", "total amount", "grand total", "amount due", "gross amount", "invoice total", "amount incl tax"],
    "currency": ["currency", "ccy", "currency code"],
    "description": ["description", "item", "item description", "product", "service", "line description", "details"],
    "quantity": ["quantity", "qty", "units"],
    "unit_price": ["unit price", "price", "rate", "unit cost"],
    "amount": ["amount", "line total", "line amount", "extended price", "line value"],
}


def _norm(h: str) -> str:
    return re.sub(r"[^a-z0-9#]+", " ", str(h).lower()).strip()


def map_columns(columns: list[str]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    used = set()
    normed = {c: _norm(c) for c in columns}
    # exact synonym matches first, then prefix/contains
    for pass_ in ("exact", "contains"):
        for field, syns in SYNONYMS.items():
            if field in mapping:
                continue
            for c, n in normed.items():
                if c in used:
                    continue
                if (pass_ == "exact" and n in syns) or (pass_ == "contains" and any(n.startswith(s) for s in syns if len(s) > 3)):
                    mapping[field] = c
                    used.add(c)
                    break
    return mapping


def can_map(page: PageResult) -> bool:
    cols = (page.meta or {}).get("columns") or []
    m = map_columns(cols)
    return "invoice_number" in m and any(k in m for k in ("total", "amount", "subtotal"))


def _num(v):
    d = parse_amount(v)
    return float(d) if d is not None else None


def extract_sheet(page: PageResult) -> list[InvoiceOut]:
    rows = page.tables or []
    m = map_columns((page.meta or {}).get("columns") or [])
    groups: "OrderedDict[str, list[tuple[int, dict]]]" = OrderedDict()
    for i, r in enumerate(rows):
        no = r.get(m["invoice_number"])
        if no is None or str(no).strip() == "":
            continue
        groups.setdefault(str(no).strip(), []).append((i, r))

    has_lines = "description" in m or ("amount" in m and "total" not in m)
    out = []
    for no, grp in groups.items():
        first = grp[0][1]

        def first_val(field):
            if field not in m:
                return None
            for _, r in grp:
                v = r.get(m[field])
                if v not in (None, ""):
                    return v
            return None

        conf = FieldConfidence(invoice_number=1.0)
        ev = FieldEvidence(invoice_number=f"{m['invoice_number']}={no}")
        inv = InvoiceOut(invoice_number=no, page_start=page.page_no, page_end=page.page_no)
        d, amb = parse_date(first_val("invoice_date"))
        if d:
            inv.invoice_date, conf.invoice_date = d.isoformat(), 0.6 if amb else 1.0
        for f in ("supplier_name", "customer_name"):
            v = first_val(f)
            if v is not None:
                setattr(inv, f, str(v).strip())
                setattr(conf, f, 1.0)
        for f in ("subtotal", "tax", "total"):
            v = _num(first_val(f))
            if v is not None:
                setattr(inv, f, v)
                setattr(conf, f, 1.0)
        cur = normalize_currency(str(first_val("currency"))) if first_val("currency") else None
        if cur:
            inv.currency, conf.currency = cur, 1.0
        if has_lines:
            for _, r in grp:
                li = LineItemOut(
                    description=str(r.get(m["description"])) if "description" in m and r.get(m["description"]) is not None else None,
                    quantity=_num(r.get(m["quantity"])) if "quantity" in m else None,
                    unit_price=_num(r.get(m["unit_price"])) if "unit_price" in m else None,
                    amount=_num(r.get(m["amount"])) if "amount" in m else None,
                )
                if any(v is not None for v in li.model_dump().values()):
                    inv.line_items.append(li)
            conf.line_items = 1.0 if inv.line_items else 0
        for f in ("invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency"):
            if f in m and getattr(inv, f) is not None:
                setattr(ev, f, f"{m[f]}={first.get(m[f])}"[:80])
        rows_idx = [i for i, _ in grp]
        inv.uncertain_notes = f"sheet '{page.label}' rows {rows_idx[0] + 1}-{rows_idx[-1] + 1}"
        inv.confidence, inv.evidence = conf, ev
        out.append(inv)
    return out
