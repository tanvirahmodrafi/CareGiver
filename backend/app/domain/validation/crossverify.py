"""Cross-verification of invoices across documents (PDF↔PDF, PDF↔Excel/CSV).

Invoices are matched on normalised invoice number (and supplier when both sides have it), then each
field is compared with type-aware equality: amounts within tolerance, dates by value, names fuzzy."""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from difflib import SequenceMatcher

from app.core.config import get_settings
from app.domain.extraction.normalize import parse_amount, parse_date

COMPARE_FIELDS = ["invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency"]


@dataclass
class FieldDiff:
    field: str
    a: object
    b: object
    match: bool


def _norm_no(s) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower()).lstrip("0")


def _name_eq(a, b) -> bool:
    na = re.sub(r"\b(ltd|limited|inc|llc|co|corp|corporation|plc|gmbh)\b|[^a-z0-9 ]", "", str(a).lower()).split()
    nb = re.sub(r"\b(ltd|limited|inc|llc|co|corp|corporation|plc|gmbh)\b|[^a-z0-9 ]", "", str(b).lower()).split()
    return SequenceMatcher(None, " ".join(na), " ".join(nb)).ratio() >= 0.85


def field_equal(field: str, a, b) -> bool:
    if a in (None, "") and b in (None, ""):
        return True
    if a in (None, "") or b in (None, ""):
        return False
    if field in ("subtotal", "tax", "total", "amount"):
        da, db = parse_amount(a), parse_amount(b)
        return da is not None and db is not None and abs(da - db) <= Decimal(str(get_settings().amount_tolerance))
    if field == "invoice_date":
        return parse_date(a)[0] == parse_date(b)[0]
    if field in ("supplier_name", "customer_name"):
        return _name_eq(a, b)
    return str(a).strip().upper() == str(b).strip().upper()


def compare(a: dict, b: dict) -> list[FieldDiff]:
    diffs = [FieldDiff(f, a.get(f), b.get(f), field_equal(f, a.get(f), b.get(f))) for f in COMPARE_FIELDS]
    la, lb = a.get("line_items") or [], b.get("line_items") or []
    if la and lb:  # header-only exports (no line items) are not penalised
        sa = sum((parse_amount(x.get("amount")) or 0) for x in la)
        sb = sum((parse_amount(x.get("amount")) or 0) for x in lb)
        diffs.append(FieldDiff("line_items_count", len(la), len(lb), len(la) == len(lb)))
        diffs.append(FieldDiff("line_items_sum", str(sa), str(sb), field_equal("amount", sa, sb)))
    return diffs


def match_invoices(side_a: list[dict], side_b: list[dict]) -> list[tuple[dict, dict | None]]:
    """Pair each invoice in A with its counterpart in B (or None if missing)."""
    index: dict[str, list[dict]] = {}
    for inv in side_b:
        index.setdefault(_norm_no(inv.get("invoice_number")), []).append(inv)
    pairs = []
    for inv in side_a:
        cands = index.get(_norm_no(inv.get("invoice_number")), []) if inv.get("invoice_number") else []
        if len(cands) > 1 and inv.get("supplier_name"):
            cands = [c for c in cands if c.get("supplier_name") and _name_eq(c["supplier_name"], inv["supplier_name"])] or cands
        pairs.append((inv, cands[0] if cands else None))
    return pairs
