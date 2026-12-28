"""LLM (OpenRouter) failure scenarios: every way the AI call can go wrong must end in the right class of error,
so the worker either retries (temporary problems) or fails the document with a readable reason (permanent ones).
No network: a fake transport plays the role of OpenRouter."""
import httpx
import pytest

from app.domain.extraction.schema import ExtractionResult, InvoiceOut
from app.domain.pages import PageResult
from app.infrastructure.llm.openrouter import LLMAPIError, LLMTransientError, LLMUnavailable, available
from app.services.extraction import choose_extractor, extract_document
from tests.openrouter_fake import FakeOpenRouter, completion, error

PAGE = [PageResult(1, "Acme Ltd INVOICE\nInvoice No: INV-1\nTotal: 10.00 USD")]
GOOD = ExtractionResult(invoices=[InvoiceOut(invoice_number="INV-1", supplier_name="Acme Ltd", total=10.0, currency="USD")])


def run(reply):
    return extract_document(PAGE, "pdf", client=FakeOpenRouter(reply).client)


# ---------------------------------------------------------------- temporary: the worker retries these

@pytest.mark.parametrize("status", [408, 429, 500, 502, 503, 504, 529])
def test_retryable_http_errors(status):
    with pytest.raises(LLMTransientError, match=str(status)):
        run(error(status, "provider overloaded"))


@pytest.mark.parametrize("exc", [httpx.ConnectTimeout("connect timed out"), httpx.ReadTimeout("read timed out"),
                                 httpx.ConnectError("connection refused"), httpx.RemoteProtocolError("peer closed")])
def test_network_errors_and_timeouts_are_retryable(exc):
    with pytest.raises(LLMTransientError):
        run(exc)


def test_non_json_body_is_retryable():
    with pytest.raises(LLMTransientError, match="non-JSON"):
        run(httpx.Response(200, text="<html>Bad gateway</html>"))


def test_error_inside_200_response_is_classified():
    """OpenRouter can return HTTP 200 with an `error` object when the upstream provider fails."""
    with pytest.raises(LLMTransientError):
        run({"error": {"code": 502, "message": "upstream provider error"}})
    with pytest.raises(LLMAPIError):
        run({"error": {"code": 400, "message": "context length exceeded"}})


# ---------------------------------------------------------------- permanent: the document fails with the reason

@pytest.mark.parametrize("status,msg", [(400, "invalid request"), (401, "No auth credentials found"),
                                        (402, "Insufficient credits"), (403, "moderation flagged"),
                                        (404, "No endpoints found for model")])
def test_permanent_http_errors(status, msg):
    with pytest.raises(LLMAPIError) as e:
        run(error(status, msg))
    assert e.value.status == status and msg in str(e.value)


# ---------------------------------------------------------------- the model answered, but the answer is unusable

@pytest.mark.parametrize("reply,match", [
    (completion("this is not json"), "not valid JSON"),
    (completion('{"invoices": [{"total": "a lot"}]}'), "does not match the invoice schema"),
    (completion('{"invoices": [', finish_reason="length"), "cut off"),
    (completion(None, refusal="I can't help with that"), "declined"),
    (completion(""), "empty reply"),
    ({"id": "x", "choices": []}, "no choices"),
])
def test_unusable_model_output(reply, match):
    with pytest.raises(LLMUnavailable, match=match):
        run(reply)


def test_json_in_code_fence_is_accepted():
    res, *_ = run(completion("```json\n" + GOOD.model_dump_json() + "\n```"))
    assert res.invoices[0].invoice_number == "INV-1"


def test_no_invoice_document():
    res, *_ = run(ExtractionResult(is_invoice_document=False, invoices=[]))
    assert res.invoices == [] and not res.is_invoice_document


def test_large_document_is_split_into_several_calls(monkeypatch):
    """A document larger than one request's budget is sent in chunks; results are merged."""
    from app.core.config import get_settings
    monkeypatch.setattr(get_settings(), "max_chars_per_extraction", 200)
    pages = [PageResult(i, f"INVOICE\nInvoice No: INV-{i}\n" + "line\n" * 40 + "Total: 1.00") for i in range(1, 4)]
    fake = FakeOpenRouter([ExtractionResult(invoices=[InvoiceOut(invoice_number=f"INV-{i}")]) for i in range(1, 4)])
    res, *_ = extract_document(pages, "pdf", client=fake.client)
    assert len(fake.requests) == 3
    assert [i.invoice_number for i in res.invoices] == ["INV-1", "INV-2", "INV-3"]


# ---------------------------------------------------------------- choosing the extractor from configuration

def test_extractor_choice(monkeypatch):
    from app.core.config import get_settings
    s = get_settings()
    monkeypatch.setattr(s, "openrouter_api_key", "")
    monkeypatch.setattr(s, "extractor", "auto")
    assert not available() and choose_extractor() == "rules"        # no key: rule-based fallback
    monkeypatch.setattr(s, "openrouter_api_key", "sk-or-test")
    assert available() and choose_extractor() == "llm"               # key set: LLM
    monkeypatch.setattr(s, "extractor", "rules")
    assert choose_extractor() == "rules"                             # forced rules even with a key


@pytest.mark.parametrize("raw,want", [("auto", "auto"), ("LLM", "llm"), ("claude", "llm"), ("openrouter", "llm"), ("rules", "rules")])
def test_extractor_setting_aliases(raw, want):
    from app.core.config import Settings
    assert Settings(extractor=raw).extractor == want


def test_bad_extractor_setting_is_rejected():
    from pydantic import ValidationError

    from app.core.config import Settings
    with pytest.raises(ValidationError):
        Settings(extractor="gpt")


# ---------------------------------------------------------------- what the worker does with each class

def test_worker_retries_temporary_errors_with_backoff_then_gives_up(monkeypatch):
    """Celery runs eagerly in tests (no real retries), so the retry decision is checked directly."""
    from contextlib import nullcontext
    from types import SimpleNamespace

    from app.core.config import get_settings
    from app.worker import tasks
    monkeypatch.setattr(get_settings(), "celery_eager", False)
    monkeypatch.setattr(tasks, "session_scope", lambda: nullcontext(None))
    monkeypatch.setattr(tasks, "log_event", lambda *a, **k: None)
    failed = []
    monkeypatch.setattr(tasks, "_fail", lambda doc_id, msg, stage: failed.append(msg))

    class Retry(Exception):
        pass

    def task(retries):
        def retry(exc, countdown):
            return Retry(countdown)
        return SimpleNamespace(request=SimpleNamespace(retries=retries), max_retries=3, retry=retry)

    exc = LLMTransientError("OpenRouter 429: rate limited")
    for n, wait in [(0, 5), (1, 10), (2, 20)]:                # exponential backoff
        with pytest.raises(Retry) as r:
            tasks._retry_or_fail(task(n), "doc", exc, "extracting")
        assert r.value.args == (wait,)
    tasks._retry_or_fail(task(3), "doc", exc, "extracting")   # 4th failure: give up with the reason
    assert failed == ["LLMTransientError: OpenRouter 429: rate limited"]
    assert LLMTransientError in tasks.TRANSIENT and LLMAPIError not in tasks.TRANSIENT
