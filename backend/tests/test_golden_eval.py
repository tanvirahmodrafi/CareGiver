"""Golden-dataset evaluation, automated.

Regenerates the labelled golden dataset (eval/synth.py, seed 7: the same 54 files as eval/dataset), uploads it
through the real API with the real pipeline code (Celery runs in-process, real PostgreSQL), scores every
extracted field against the labels with the same scorer as eval/run_eval.py, and writes a report with:

  extraction accuracy (overall, per field, per input type), invoice detection, line items,
  validation catches, processing time (avg / p50 / p95, per type), document success rate and failure rate.

The asserts are regression gates: they fail the build if quality drops below the measured baseline.

  pytest -m golden                                   # rule-based extractor (no API key needed)
  GOLDEN_EXTRACTOR=llm LIVE_OPENROUTER_API_KEY=sk-or-... pytest -m golden -s    # measure the LLM (paid calls)

Report: eval/results/golden_pytest_<extractor>.json (git-ignored).
"""
import json
import os
import time
from pathlib import Path

import pytest

import run_eval
import synth

pytestmark = pytest.mark.golden

ROOT = Path(__file__).resolve().parents[2]
SECOND_BATCH = ("dup_copy.pdf", "line_items_semicolon.csv")   # duplicates must arrive after their originals

# Gates: the rule-based baseline measured 98.0% field accuracy and 100% success on this dataset.
GATES = {"field_accuracy_overall": 0.95, "invoice_recall": 0.97, "invoice_precision": 0.97,
         "success_rate": 1.0, "p95_ms": 30_000}


@pytest.fixture(scope="module")
def golden(tmp_path_factory):
    d = tmp_path_factory.mktemp("golden")
    synth.build_dataset(d, seed=7, n_single=40)
    items = json.loads((d / "labels.json").read_text())
    shipped = ROOT / "eval" / "dataset" / "labels.json"
    if shipped.exists():   # the regenerated set must be the golden set, byte for byte in its labels
        assert items == json.loads(shipped.read_text()), "eval/dataset differs from the seed-7 golden set"
    return d, items


def _upload(client, paths, chunk=25):
    out = {"accepted": [], "rejected": []}
    for i in range(0, len(paths), chunk):
        r = client.post("/api/documents", files=[("files", (p.name, p.read_bytes())) for p in paths[i:i + chunk]])
        assert r.status_code == 202, r.text
        out["accepted"] += r.json()["accepted"]
        out["rejected"] += r.json()["rejected"]
    return out


def test_golden_dataset_evaluation(client, golden, monkeypatch):
    d, items = golden
    mode = os.environ.get("GOLDEN_EXTRACTOR", "rules")
    if mode == "llm":
        key = os.environ.get("LIVE_OPENROUTER_API_KEY")
        if not key:
            pytest.skip("GOLDEN_EXTRACTOR=llm needs LIVE_OPENROUTER_API_KEY")
        from app.core.config import get_settings
        monkeypatch.setattr(get_settings(), "extractor", "llm")
        monkeypatch.setattr(get_settings(), "openrouter_api_key", key)

    first = [d / i["filename"] for i in items if i["filename"] not in SECOND_BATCH]
    second = [d / i["filename"] for i in items if i["filename"] in SECOND_BATCH]
    t0 = time.time()
    up = _upload(client, first)
    up2 = _upload(client, second)
    wall = time.time() - t0

    docs, results = {}, {}
    for a in up["accepted"] + up2["accepted"]:
        docs[a["filename"]] = client.get(f"/api/documents/{a['id']}").json()
        results[a["filename"]] = client.get(f"/api/documents/{a['id']}/results").json()
    for r in up["rejected"] + up2["rejected"]:
        docs[r["filename"]] = {"status": "failed", "error": r["reason"], "processing_ms": None, "page_count": None}

    rep = run_eval.build_report(items, docs, results, wall, label=f"pytest-golden-{mode}")
    out = ROOT / "eval" / "results"
    out.mkdir(exist_ok=True)
    (out / f"golden_pytest_{mode}.json").write_text(json.dumps(rep, indent=2, default=str))

    docs_m, det, tm = rep["documents"], rep["invoice_detection"], rep["timing"]
    print(f"\n[golden/{mode}] files={rep['dataset']['files']} invoices={rep['dataset']['labelled_invoices']} "
          f"field_accuracy={rep['field_accuracy_overall']:.3f} detection P/R={det['precision']:.3f}/{det['recall']:.3f} "
          f"success_rate={docs_m['success_rate']:.3f} failure_rate={rep['failure_rate_all_docs']:.3f} "
          f"corrupt_rejected={docs_m['corrupt_correctly_failed']}/{docs_m['corrupt_or_blank']} "
          f"avg={tm['avg_ms']}ms p95={tm['p95_ms']}ms wall={tm['batch_wall_clock_s']}s")

    # every labelled document accounted for
    assert set(docs) == {i["filename"] for i in items}
    # extraction accuracy
    assert rep["field_accuracy_overall"] >= GATES["field_accuracy_overall"], rep["misses"][:10]
    assert det["recall"] >= GATES["invoice_recall"] and det["precision"] >= GATES["invoice_precision"]
    # document success / failure: every valid file processed, every corrupt or blank file rejected, nothing else failed
    assert docs_m["success_rate"] >= GATES["success_rate"], docs_m["unexpected_failures"]
    assert docs_m["corrupt_correctly_failed"] == docs_m["corrupt_or_blank"]
    assert rep["failure_rate_all_docs"] == pytest.approx(docs_m["corrupt_or_blank"] / len(items))
    # validation: planted errors and duplicates go to a human
    inj_ok, inj_n = map(int, rep["validation"]["injected_errors_routed_to_review"].split("/"))
    dup_ok, dup_n = map(int, rep["validation"]["duplicates_detected"].split("/"))
    assert inj_ok >= inj_n - 1 and dup_ok == dup_n
    # processing time
    assert tm["p95_ms"] is not None and tm["p95_ms"] <= GATES["p95_ms"]
