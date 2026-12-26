"""AI information extraction: Claude path (mocked client), rule extractor, spreadsheet mapping, grounding."""
from types import SimpleNamespace

import pytest

from app.extract import extract_document, grounding_check
from app.extract.normalize import parse_amount, parse_date
from app.extract.schema import ExtractionResult, FieldConfidence, FieldEvidence, InvoiceOut, LineItemOut
from app.extract.segment import pack_chunks, split_invoices
from app.ingest import read_all
from app.ingest.types import PageResult

TEXT = """Acme Widgets Ltd                    INVOICE
Invoice No: INV-2024-0042
Invoice Date: 2024-03-15
Bill To: Riverside Clinic
Description          Qty    Unit Price    Amount
Printer toner black    2       50.00      100.00
Subtotal   $100.00
Tax (10%)   $10.00
Total   $110.00
All amounts in USD."""


class FakeMessages:
    def __init__(self, result, stop_reason="end_turn"):
        self.result, self.stop_reason, self.calls = result, stop_reason, []

    def parse(self, **kw):
        self.calls.append(kw)
        return SimpleNamespace(parsed_output=self.result, stop_reason=self.stop_reason, model=kw["model"],
                               stop_details=None, usage=SimpleNamespace(input_tokens=100, output_tokens=50, cache_read_input_tokens=0))


def fake_client(result, stop_reason="end_turn"):
    return SimpleNamespace(beta=SimpleNamespace(messages=FakeMessages(result, stop_reason)))


def claude_result(**over):
    inv = InvoiceOut(page_start=1, page_end=1, invoice_number="INV-2024-0042", invoice_date="2024-03-15",
                     supplier_name="Acme Widgets Ltd", customer_name="Riverside Clinic", subtotal=100.0, tax=10.0,
                     total=110.0, currency="USD",
                     line_items=[LineItemOut(description="Printer toner black", quantity=2, unit_price=50, amount=100)],
                     confidence=FieldConfidence(invoice_number=0.95, invoice_date=0.95, supplier_name=0.9, customer_name=0.9,
                                                subtotal=0.95, tax=0.95, total=0.95, currency=0.8, line_items=0.9),
                     evidence=FieldEvidence(invoice_date="Invoice Date: 2024-03-15"))
    for k, v in over.items():
        setattr(inv, k, v)
    return ExtractionResult(invoices=[inv])


def test_claude_extraction_returns_structured_json():
    client = fake_client(claude_result())
    res, name, usage = extract_document([PageResult(1, TEXT)], "pdf", client=client)
    inv = res.invoices[0]
    assert name == "claude"
    assert (inv.invoice_number, inv.total, inv.currency) == ("INV-2024-0042", 110.0, "USD")
    call = client.beta.messages.calls[0]
    assert call["output_format"] is ExtractionResult           # schema-constrained output
    assert "=== PAGE 1 ===" in call["messages"][0]["content"]  # page markers for page ranges
    assert call["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert usage[0]["input_tokens"] == 100
    ExtractionResult.model_validate(res.model_dump())           # round-trips as JSON


def test_missing_fields_stay_null_not_invented():
    res, *_ = extract_document([PageResult(1, TEXT)], "pdf",
                               client=fake_client(claude_result(customer_name=None, tax=None)))
    inv = res.invoices[0]
    assert inv.customer_name is None and inv.tax is None


def test_grounding_check_flags_hallucinated_values():
    res, *_ = extract_document([PageResult(1, TEXT)], "pdf",
                               client=fake_client(claude_result(total=999.99, supplier_name="Imaginary Corp")))
    inv = res.invoices[0]
    assert inv.confidence.total <= 0.3 and inv.confidence.supplier_name <= 0.3
    assert "total" in inv.uncertain_notes and "supplier_name" in inv.uncertain_notes


def test_grounding_accepts_reformatted_numbers():
    inv = claude_result().invoices[0]
    assert grounding_check(inv, TEXT) == []


def test_refusal_or_truncation_raises():
    from app.extract.llm import LLMUnavailable
    with pytest.raises(LLMUnavailable):
        extract_document([PageResult(1, TEXT)], "pdf", client=fake_client(None, stop_reason="max_tokens"))


def test_rules_extractor_on_text():
    res, name, _ = extract_document([PageResult(1, TEXT)], "pdf")
    inv = res.invoices[0]
    assert name == "rules"
    assert inv.invoice_number == "INV-2024-0042"
    assert inv.invoice_date == "2024-03-15"
    assert inv.supplier_name == "Acme Widgets Ltd"
    assert (inv.subtotal, inv.tax, inv.total) == (100.0, 10.0, 110.0)
    assert inv.currency == "USD"
    assert len(inv.line_items) == 1 and inv.line_items[0].amount == 100.0


def test_rules_extractor_no_invoice_returns_empty():
    res, *_ = extract_document([PageResult(1, "Meeting notes: discuss roadmap and hiring.")], "pdf")
    assert res.invoices == [] and not res.is_invoice_document


def test_segmentation_splits_multi_invoice_pdf(dataset):
    d, items = dataset
    pages = read_all(str(d / "batch_8_invoices.pdf"), "pdf")
    segs = split_invoices(pages)
    assert len(segs) == len(items["batch_8_invoices.pdf"].invoices)
    chunks = pack_chunks(segs, max_chars=3000)
    # an invoice never straddles two chunks
    seg_of = {p.page_no: i for i, s in enumerate(segs) for p in s.pages}
    for a, b in zip(chunks, chunks[1:]):
        assert seg_of[a[-1].page_no] != seg_of[b[0].page_no]


def test_spreadsheet_header_level_mapping(dataset):
    d, items = dataset
    res, name, _ = extract_document(read_all(str(d / "ap_export.xlsx"), "xlsx"), "xlsx")
    truth = items["ap_export.xlsx"].invoices
    assert "columns" in name
    assert [i.invoice_number for i in res.invoices] == [t["invoice_number"] for t in truth]
    assert all(abs(i.total - float(t["total"])) < 0.01 for i, t in zip(res.invoices, truth))


def test_csv_line_level_grouping(dataset):
    d, items = dataset
    res, *_ = extract_document(read_all(str(d / "line_items.csv"), "csv"), "csv")
    truth = items["line_items.csv"].invoices
    assert len(res.invoices) == len(truth)
    for i, t in zip(res.invoices, truth):
        assert len(i.line_items) == len(t["line_items"])


@pytest.mark.parametrize("raw,val", [("1,234.56", "1234.56"), ("1.234,56", "1234.56"), ("(50.00)", "-50.00"),
                                     ("€ 99", "99"), ("abc", None)])
def test_parse_amount(raw, val):
    r = parse_amount(raw)
    assert (str(r) if r is not None else None) == val


def test_parse_date_ambiguity():
    assert parse_date("15/03/2024") == (parse_date("2024-03-15")[0], False)
    assert parse_date("03/04/2024")[1] is True


@pytest.mark.live
def test_live_claude_extraction():
    """Runs only with `pytest -m live` and real credentials."""
    import os
    if not os.environ.get("LIVE_ANTHROPIC_API_KEY"):
        pytest.skip("set LIVE_ANTHROPIC_API_KEY")
    import anthropic
    res, *_ = extract_document([PageResult(1, TEXT)], "pdf", client=anthropic.Anthropic(api_key=os.environ["LIVE_ANTHROPIC_API_KEY"]))
    assert res.invoices[0].invoice_number == "INV-2024-0042"
