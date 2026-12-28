"""The LLM path through the whole system: upload -> worker -> OpenRouter (faked) -> validation -> DB -> API.
Checks that AI success, AI outages and bad AI output each leave the document in the right, explained state.
Needs PostgreSQL (skipped otherwise)."""
import threading

import pytest

from app.domain.extraction.schema import ExtractionResult, FieldConfidence, InvoiceOut, LineItemOut
from tests.conftest import upload
from tests.openrouter_fake import FakeOpenRouter, completion, error


@pytest.fixture()
def fake_llm(monkeypatch):
    """Switch the pipeline to the LLM extractor and point it at a fake OpenRouter. Returns a setter."""
    from app.core.config import get_settings
    from app.infrastructure.llm import openrouter as llm
    s = get_settings()
    monkeypatch.setattr(s, "extractor", "llm")
    monkeypatch.setattr(s, "openrouter_api_key", "sk-or-test")
    monkeypatch.setattr(llm, "_sem", threading.BoundedSemaphore(1))
    state = {}

    def set_reply(reply):
        state["fake"] = FakeOpenRouter(reply)
        monkeypatch.setattr(llm, "_client", state["fake"].client)
        return state["fake"]
    return set_reply


def truth_result(t: dict) -> ExtractionResult:
    """What a perfect model would return for a labelled invoice."""
    return ExtractionResult(invoices=[InvoiceOut(
        page_start=1, page_end=1, **{k: t[k] for k in ("invoice_number", "invoice_date", "supplier_name", "customer_name", "currency")},
        subtotal=float(t["subtotal"]), tax=float(t["tax"]), total=float(t["total"]),
        line_items=[LineItemOut(description=li["description"], quantity=float(li["quantity"]), unit_price=float(li["unit_price"]),
                                amount=float(li["amount"])) for li in t["line_items"]],
        confidence=FieldConfidence(**{f: 0.95 for f in FieldConfidence.model_fields}))])


def doc_of(client, doc):
    return client.get(f"/api/documents/{doc['id']}").json()


def test_llm_extraction_end_to_end(client, dataset, fake_llm):
    d, items = dataset
    truth = items["inv_000_digital.pdf"].invoices[0]
    fake = fake_llm(truth_result(truth))
    doc = doc_of(client, upload(client, d / "inv_000_digital.pdf")["accepted"][0])
    assert doc["status"] == "extracted", doc
    assert doc["extractor"] == "llm"
    assert len(fake.requests) == 1
    inv = client.get(f"/api/documents/{doc['id']}/results").json()["invoices"][0]
    assert inv["invoice_number"] == truth["invoice_number"] and float(inv["total"]) == float(truth["total"])
    extract_event = next(e for e in doc["events"] if e["stage"] == "extract")
    assert extract_event["detail"]["llm_usage"][0]["input_tokens"] == 100        # token usage is recorded


@pytest.mark.parametrize("reply,reason", [
    (error(401, "No auth credentials found"), "OpenRouter API error 401: No auth credentials found"),
    (error(402, "Insufficient credits"), "OpenRouter API error 402"),
    (error(503, "provider overloaded"), "LLMTransientError"),
    (completion("not json at all"), "not valid JSON"),
    (completion('{"invoices": [', finish_reason="length"), "cut off"),
])
def test_llm_failure_marks_document_failed_with_reason(client, dataset, fake_llm, reply, reason):
    d, _ = dataset
    fake_llm(reply)
    doc = doc_of(client, upload(client, d / "inv_000_digital.pdf")["accepted"][0])
    assert doc["status"] == "failed"
    assert reason in doc["error"]
    assert doc["stage"] == "extracting"                    # the user can see where it stopped
    assert any(e["status"] == "error" for e in doc["events"])


def test_ai_outage_then_reprocess_recovers(client, dataset, fake_llm):
    d, items = dataset
    fake_llm(error(503, "provider overloaded"))
    doc = upload(client, d / "inv_000_digital.pdf")["accepted"][0]
    assert doc_of(client, doc)["status"] == "failed"
    fake_llm(truth_result(items["inv_000_digital.pdf"].invoices[0]))   # provider is back
    assert doc["id"] in client.post("/api/documents/reprocess-failed").json()["requeued"]
    again = doc_of(client, doc)
    assert again["status"] == "extracted" and again["attempts"] == 2 and again["error"] is None


def test_ai_outage_does_not_fail_a_column_mapped_spreadsheet(client, dataset, fake_llm):
    """ap_export.xlsx has an invoice sheet (read by the column mapper, no AI) and a notes sheet the mapper
    can't read, which goes to the LLM. If the LLM is down, the invoices must still be kept and the file must
    not fail; the notes sheet falls back to the rule extractor and the error is recorded."""
    d, items = dataset
    fake = fake_llm(error(503, "down"))
    doc = doc_of(client, upload(client, d / "ap_export.xlsx")["accepted"][0])
    assert doc["status"] in ("extracted", "needs_review"), doc["error"]
    assert doc["invoice_count"] == len(items["ap_export.xlsx"].invoices)
    assert len(fake.requests) == 1                          # only the leftover sheet was sent
    usage = next(e for e in doc["events"] if e["stage"] == "extract")["detail"]["llm_usage"]
    assert usage[0]["fallback"] == "rules" and "503" in usage[0]["error"]
