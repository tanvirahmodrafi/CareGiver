"""Validation rules for extracted invoices. Pure functions over plain dicts so they are easy to test
and can re-run after a manual correction."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from app.core.config import get_settings
from app.domain.extraction.normalize import ISO_CODES, parse_amount, parse_date

REQUIRED = ["invoice_number", "invoice_date", "supplier_name", "total"]
RECOMMENDED = ["customer_name", "subtotal", "tax", "currency"]


@dataclass
class Issue:
    rule: str
    severity: str  # error | warning
    field: str | None
    message: str

    def as_dict(self):
        return self.__dict__.copy()


def _d(v) -> Decimal | None:
    return parse_amount(v) if v is not None else None


def validate_invoice(inv: dict, line_items: list[dict], confidence: dict | None = None) -> list[Issue]:
    s = get_settings()
    tol = Decimal(str(s.amount_tolerance))
    issues: list[Issue] = []
    confidence = confidence or {}

    for f in REQUIRED:
        if inv.get(f) in (None, ""):
            issues.append(Issue("missing_field", "error", f, f"Required field '{f}' is missing"))
    for f in RECOMMENDED:
        if inv.get(f) in (None, ""):
            issues.append(Issue("missing_field", "warning", f, f"Field '{f}' is missing"))

    sub, tax, total = _d(inv.get("subtotal")), _d(inv.get("tax")), _d(inv.get("total"))
    for f, v in (("subtotal", sub), ("tax", tax), ("total", total)):
        raw = inv.get(f)
        if raw not in (None, "") and v is None:
            issues.append(Issue("invalid_number", "error", f, f"'{f}' is not a valid number: {raw!r}"))
    if total is not None and total < 0:
        issues.append(Issue("negative_amount", "warning", "total", "Total is negative (credit note?)"))
    if tax is not None and tax < 0:
        issues.append(Issue("negative_amount", "error", "tax", "Tax is negative"))
    if sub is not None and tax is not None and sub > 0 and tax > sub:
        issues.append(Issue("tax_rate_implausible", "warning", "tax", f"Tax {tax} exceeds subtotal {sub}"))
    if sub is not None and tax is not None and total is not None:
        if abs(sub + tax - total) > tol:
            issues.append(Issue("total_mismatch", "error", "total",
                                f"subtotal + tax = {sub + tax} but total = {total} (diff {total - sub - tax})"))
    elif sub is not None and total is not None and tax is None and abs(sub - total) > tol:
        issues.append(Issue("total_mismatch", "warning", "total", f"No tax shown but subtotal {sub} != total {total}"))

    # line items
    amounts = []
    for i, li in enumerate(line_items, start=1):
        q, up, amt = _d(li.get("quantity")), _d(li.get("unit_price")), _d(li.get("amount"))
        if amt is not None:
            amounts.append(amt)
        if q is not None and up is not None and amt is not None:
            if abs(q * up - amt) > max(tol, abs(amt) * Decimal("0.005")):
                issues.append(Issue("line_item_mismatch", "error", f"line_items[{i}]",
                                    f"Line {i}: {q} × {up} = {q * up} but amount = {amt}"))
        if q is not None and q < 0:
            issues.append(Issue("invalid_number", "warning", f"line_items[{i}]", f"Line {i}: negative quantity"))
    if amounts:
        lsum = sum(amounts)
        target = sub if sub is not None else (total - tax if total is not None and tax is not None else None)
        if target is not None and abs(lsum - target) > tol * max(1, len(amounts)):
            label = "subtotal" if sub is not None else "total - tax"
            issues.append(Issue("line_items_sum_mismatch", "error", "line_items",
                                f"Sum of line items {lsum} != {label} {target} (diff {target - lsum})"))
    elif inv.get("total") is not None:
        issues.append(Issue("missing_line_items", "warning", "line_items", "No line items extracted"))

    # date sanity
    if inv.get("invoice_date"):
        d, _ = parse_date(inv["invoice_date"])
        if d is None:
            issues.append(Issue("invalid_date", "error", "invoice_date", f"Unparseable date {inv['invoice_date']!r}"))
        elif d > date.today() + timedelta(days=1):
            issues.append(Issue("future_date", "error", "invoice_date", f"Invoice date {d} is in the future"))
        elif d.year < 2000:
            issues.append(Issue("implausible_date", "warning", "invoice_date", f"Invoice date {d} is very old"))

    cur = inv.get("currency")
    if cur and cur.upper() not in ISO_CODES:
        issues.append(Issue("invalid_currency", "error", "currency", f"Unknown currency code {cur!r}"))

    for f, c in confidence.items():
        if f in ("line_items",):
            continue
        if inv.get(f) not in (None, "") and c is not None and c < s.low_confidence_threshold:
            issues.append(Issue("low_confidence", "warning", f, f"Low extraction confidence ({c:.2f}) for '{f}'"))
    return issues


def needs_review(issues: list[Issue]) -> bool:
    """Any error, or a warning that affects money/identity, sends the record to manual review."""
    if any(i.severity == "error" for i in issues):
        return True
    return any(i.rule == "low_confidence" and i.field in ("total", "invoice_number", "supplier_name", "subtotal", "tax")
               for i in issues)
