"""Validation rules, duplicate keys and cross-verification."""
from datetime import date, timedelta

from app.domain.validation.crossverify import compare, field_equal, match_invoices
from app.domain.validation.duplicates import dedup_key
from app.domain.validation.rules import needs_review, validate_invoice

GOOD = {"invoice_number": "INV-1", "invoice_date": "2024-03-15", "supplier_name": "Acme", "customer_name": "Bob",
        "subtotal": "100.00", "tax": "10.00", "total": "110.00", "currency": "USD"}
LINES = [{"description": "A", "quantity": "2", "unit_price": "25.00", "amount": "50.00"},
         {"description": "B", "quantity": "1", "unit_price": "50.00", "amount": "50.00"}]


def rules(issues):
    return {i.rule for i in issues}


def test_clean_invoice_passes():
    issues = validate_invoice(GOOD, LINES)
    assert not issues and not needs_review(issues)


def test_missing_required_fields():
    issues = validate_invoice({**GOOD, "invoice_number": None, "total": None}, LINES)
    errs = {(i.rule, i.field) for i in issues if i.severity == "error"}
    assert ("missing_field", "invoice_number") in errs and ("missing_field", "total") in errs
    assert needs_review(issues)


def test_total_mismatch():
    issues = validate_invoice({**GOOD, "total": "120.00"}, LINES)
    assert "total_mismatch" in rules(issues) and needs_review(issues)


def test_tolerance_allows_rounding():
    assert "total_mismatch" not in rules(validate_invoice({**GOOD, "total": "110.01"}, LINES))


def test_line_item_arithmetic():
    bad = [{**LINES[0], "amount": "55.00"}, LINES[1]]
    r = rules(validate_invoice(GOOD, bad))
    assert "line_item_mismatch" in r and "line_items_sum_mismatch" in r


def test_invalid_numbers_and_currency():
    r = rules(validate_invoice({**GOOD, "tax": "ten", "currency": "XYZ"}, LINES))
    assert "invalid_number" in r and "invalid_currency" in r


def test_future_date():
    future = (date.today() + timedelta(days=30)).isoformat()
    assert "future_date" in rules(validate_invoice({**GOOD, "invoice_date": future}, LINES))


def test_low_confidence_flags_review():
    issues = validate_invoice(GOOD, LINES, confidence={"total": 0.3, "customer_name": 0.9})
    assert any(i.rule == "low_confidence" and i.field == "total" for i in issues)
    assert needs_review(issues)


def test_dedup_key_normalises():
    a = dedup_key("Acme Widgets Ltd", "INV-0042", "1,100.00")
    b = dedup_key("ACME WIDGETS LTD.", "inv 0042", 1100)
    assert a == b and a != dedup_key("Acme Widgets Ltd", "INV-0043", 1100)
    assert dedup_key("Acme", None, 1) is None


def test_crossverify_match_and_mismatch():
    a = [{**GOOD, "line_items": LINES}, {**GOOD, "invoice_number": "INV-2"}]
    b = [{**GOOD, "supplier_name": "ACME Ltd", "invoice_number": "inv-1", "line_items": LINES},
         {**GOOD, "invoice_number": "INV-2", "total": "150.00"}]
    pairs = match_invoices(a, b)
    assert all(p[1] is not None for p in pairs)
    d1 = compare(*pairs[0])
    assert all(d.match for d in d1)
    d2 = {d.field: d.match for d in compare(*pairs[1])}
    assert d2["total"] is False and d2["subtotal"] is True


def test_crossverify_missing_counterpart():
    assert match_invoices([GOOD], [])[0][1] is None


def test_field_equal_types():
    assert field_equal("invoice_date", "2024-03-15", "15/03/2024")
    assert field_equal("total", "1,100.00", 1100)
    assert not field_equal("currency", "USD", "EUR")
