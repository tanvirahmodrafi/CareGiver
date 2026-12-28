"""AI information extraction: LLM path via OpenRouter (fake HTTP transport), rule extractor,
spreadsheet mapping, grounding."""
import pytest

from app.domain.extraction.normalize import parse_amount, parse_date
from app.domain.extraction.schema import ExtractionResult, FieldConfidence, FieldEvidence, InvoiceOut, LineItemOut
from app.domain.extraction.segment import pack_chunks, split_invoices
from app.domain.pages import PageResult
from app.infrastructure.ingest import read_all
from app.services.extraction import extract_document, grounding_check
from tests.openrouter_fake import FakeOpenRouter, completion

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


def llm_result(**over):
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


def test_llm_extraction_returns_structured_json(monkeypatch):
    from app.core.config import get_settings
    monkeypatch.setattr(get_settings(), "openrouter_api_key", "sk-or-test")
    monkeypatch.setattr(get_settings(), "openrouter_model", "anthropic/claude-sonnet-5.6")
    fake = FakeOpenRouter(llm_result())
    res, name, usage = extract_document([PageResult(1, TEXT)], "pdf", client=fake.client)
    inv = res.invoices[0]
    assert name == "llm"
    assert (inv.invoice_number, inv.total, inv.currency) == ("INV-2024-0042", 110.0, "USD")

    req, body = fake.requests[0], fake.bodies[0]
    assert req.url == "https://openrouter.ai/api/v1/chat/completions"
    assert req.headers["Authorization"] == "Bearer sk-or-test"
    assert body["model"] == "anthropic/claude-sonnet-5.6"
    assert body["response_format"]["type"] == "json_schema"              # schema-constrained output
    assert body["response_format"]["json_schema"]["strict"] is True
    assert body["provider"] == {"require_parameters": True}              # only providers that enforce the schema
    assert "temperature" not in body          # Sonnet 5.6 endpoints reject it; with require_parameters it would 404
    assert "=== PAGE 1 ===" in body["messages"][1]["content"]            # page markers for page ranges
    assert usage[0]["input_tokens"] == 100 and usage[0]["provider"] == "TestProvider"
    ExtractionResult.model_validate(res.model_dump())                    # round-trips as JSON


def test_strict_schema_closes_every_object():
    from app.infrastructure.llm.openrouter import RESPONSE_FORMAT
    schema = RESPONSE_FORMAT["json_schema"]["schema"]
    objects = [schema] + list(schema["$defs"].values())
    for o in objects:
        assert o["additionalProperties"] is False
        assert set(o["required"]) == set(o["properties"])
    assert "default" not in str(schema)


def test_missing_fields_stay_null_not_invented():
    res, *_ = extract_document([PageResult(1, TEXT)], "pdf",
                               client=FakeOpenRouter(llm_result(customer_name=None, tax=None)).client)
    inv = res.invoices[0]
    assert inv.customer_name is None and inv.tax is None


def test_grounding_check_flags_hallucinated_values():
    res, *_ = extract_document([PageResult(1, TEXT)], "pdf",
                               client=FakeOpenRouter(llm_result(total=999.99, supplier_name="Imaginary Corp")).client)
    inv = res.invoices[0]
    assert inv.confidence.total <= 0.3 and inv.confidence.supplier_name <= 0.3
    assert "total" in inv.uncertain_notes and "supplier_name" in inv.uncertain_notes


def test_grounding_accepts_reformatted_numbers():
    inv = llm_result().invoices[0]
    assert grounding_check(inv, TEXT) == []


def test_truncated_output_raises():
    from app.infrastructure.llm.openrouter import LLMUnavailable
    with pytest.raises(LLMUnavailable, match="cut off"):
        extract_document([PageResult(1, TEXT)], "pdf",
                         client=FakeOpenRouter(completion('{"invoices": [', finish_reason="length")).client)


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
def test_live_openrouter_extraction(monkeypatch):
    """Runs only with `pytest -m live` and a real key in LIVE_OPENROUTER_API_KEY (costs a fraction of a cent)."""
    import os
    key = os.environ.get("LIVE_OPENROUTER_API_KEY")
    if not key:
        pytest.skip("set LIVE_OPENROUTER_API_KEY")
    import httpx
    from app.core.config import get_settings
    monkeypatch.setattr(get_settings(), "openrouter_api_key", key)
    if os.environ.get("LIVE_OPENROUTER_MODEL"):
        monkeypatch.setattr(get_settings(), "openrouter_model", os.environ["LIVE_OPENROUTER_MODEL"])
    with httpx.Client(timeout=180) as client:
        res, name, usage = extract_document([PageResult(1, TEXT)], "pdf", client=client)
    inv = res.invoices[0]
    assert name == "llm"
    assert inv.invoice_number == "INV-2024-0042"
    assert (inv.subtotal, inv.tax, inv.total, inv.currency) == (100.0, 10.0, 110.0, "USD")
    assert inv.customer_name == "Riverside Clinic"
    print("live usage:", usage)


def test_temperature_is_sent_only_when_configured(monkeypatch):
    """Regression: sending temperature to a model whose endpoints don't support it, together with
    provider.require_parameters, makes OpenRouter answer 404 'No endpoints found'."""
    from app.core.config import get_settings
    from app.infrastructure.llm.openrouter import _request_body
    assert "temperature" not in _request_body("x")
    monkeypatch.setattr(get_settings(), "llm_temperature", 0.0)
    assert _request_body("x")["temperature"] == 0.0
