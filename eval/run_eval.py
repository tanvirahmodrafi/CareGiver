"""End-to-end evaluation against the running API.

Uploads the labelled synthetic dataset through the real HTTP API (queue, workers, DB and all),
waits for processing, then scores the results against ground truth:

  * per-field extraction accuracy (overall and per input variant: digital / scanned / photo / spreadsheet)
  * invoice detection precision / recall (multi-invoice PDFs, spreadsheets)
  * line-item count accuracy and amount-level F1
  * validation: detection of injected arithmetic errors and duplicates, false-alarm rate on clean invoices
  * document success rate, failure rate, correct rejection of corrupted files
  * processing time per document / per page (avg, p50, p95) and batch throughput
  * optional 1000-page stress PDF

Usage:
  python eval/run_eval.py --api http://localhost:8000 --key $API_KEY [--n 40] [--stress]
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import synth  # noqa: E402

FIELDS = ["invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency"]
DONE = {"extracted", "needs_review", "approved", "failed"}


def norm_no(s) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def field_ok(f: str, got, want) -> bool:
    if want is None:
        return got is None
    if got is None:
        return False
    if f in ("subtotal", "tax", "total"):
        try:
            return abs(float(got) - float(want)) < 0.011
        except ValueError:
            return False
    if f == "invoice_number":
        return norm_no(got) == norm_no(want)
    return re.sub(r"\s+", " ", str(got)).strip().lower() == re.sub(r"\s+", " ", str(want)).strip().lower()


def pct(x: float) -> str:
    return f"{100 * x:.1f}%"


def percentile(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    vals = sorted(vals)
    k = (len(vals) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(vals) - 1)
    return vals[lo] + (vals[hi] - vals[lo]) * (k - lo)


def variant_of(item: dict) -> str:
    tags = item["tags"]
    for t in ("digital_pdf", "scanned_pdf", "png", "jpg", "tiff", "multi_invoice_pdf", "xlsx", "xls", "csv"):
        if t in tags:
            return {"png": "image_png", "jpg": "image_jpg_photo", "tiff": "image_tiff"}.get(t, t)
    if item["kind"] == "pdf":
        return "digital_pdf"
    return item["kind"]


class Client:
    def __init__(self, base: str, key: str):
        self.c = httpx.Client(base_url=base.rstrip("/") + "/api", headers={"X-API-Key": key}, timeout=300)

    def upload(self, paths: list[Path], chunk: int = 25) -> dict:
        out = {"accepted": [], "rejected": []}
        for i in range(0, len(paths), chunk):  # API caps files per request
            files = [("files", (p.name, p.read_bytes())) for p in paths[i:i + chunk]]
            r = self.c.post("/documents", files=files)
            r.raise_for_status()
            j = r.json()
            out["accepted"] += j["accepted"]
            out["rejected"] += j["rejected"]
        return out

    def get(self, path: str, **params):
        r = self.c.get(path, params=params)
        r.raise_for_status()
        return r.json()

    def wait(self, ids: list[str], timeout: float, label: str = "") -> dict[str, dict]:
        t0 = time.time()
        pending = set(ids)
        last: dict[str, dict] = {}
        while pending and time.time() - t0 < timeout:
            for i in list(pending):
                d = self.get(f"/documents/{i}/status")
                last[i] = d
                if d["status"] in DONE:
                    pending.discard(i)
            done = len(ids) - len(pending)
            print(f"\r  {label} {done}/{len(ids)} done ({time.time() - t0:.0f}s)", end="", flush=True)
            if pending:
                time.sleep(1.0)
        print()
        return last


def score(items: list[dict], docs: dict[str, dict], results: dict[str, dict]) -> dict:
    field_hits = {f: [0, 0] for f in FIELDS}
    by_variant: dict[str, list[int]] = {}
    tp = fp = fn = 0
    li_count_ok = li_count_n = 0
    li_tp = li_fp = li_fn = 0
    err_detect = {"total_mismatch": [0, 0], "line_sum_mismatch": [0, 0]}
    injected_reviewed = injected_n = 0
    clean_inv = clean_false_alarm = 0
    dup_detected = dup_n = 0
    valid_docs = valid_ok = 0
    expected_fail = expected_fail_ok = 0
    errors_per_doc = []
    misses = []
    review_flags = matched_n = 0

    for it in items:
        d = docs.get(it["filename"])
        res = results.get(it["filename"], {"invoices": []})
        status = d["status"] if d else "missing"
        if it["expect_failure"]:
            expected_fail += 1
            expected_fail_ok += status == "failed"
            continue
        valid_docs += 1
        ok_doc = status in ("extracted", "needs_review", "approved") and len(res["invoices"]) > 0
        valid_ok += ok_doc
        if not ok_doc:
            errors_per_doc.append({"file": it["filename"], "status": status, "error": d.get("error") if d else None})
        preds = list(res["invoices"])
        variant = variant_of(it)
        vh = by_variant.setdefault(variant, [0, 0])
        used = set()
        for truth in it["invoices"]:
            match = None
            for j, p in enumerate(preds):
                if j not in used and norm_no(p["invoice_number"]) == norm_no(truth["invoice_number"]):
                    match = j
                    break
            if match is None:  # fall back: same total + supplier
                for j, p in enumerate(preds):
                    if j not in used and field_ok("total", p["total"], truth["total"]) and field_ok("supplier_name", p["supplier_name"], truth["supplier_name"]):
                        match = j
                        break
            if match is None:
                fn += 1
                for f in FIELDS:
                    field_hits[f][1] += 1
                vh[1] += len(FIELDS)
                misses.append({"file": it["filename"], "invoice": truth["invoice_number"], "reason": "not detected"})
                continue
            used.add(match)
            tp += 1
            p = preds[match]
            matched_n += 1
            review_flags += bool(p.get("needs_review"))
            for f in FIELDS:
                ok = field_ok(f, p[f], truth[f])
                field_hits[f][0] += ok
                field_hits[f][1] += 1
                vh[0] += ok
                vh[1] += 1
                if not ok:
                    misses.append({"file": it["filename"], "invoice": truth["invoice_number"], "field": f, "got": p[f], "want": truth[f]})
            if truth["line_items"] is not None:
                li_count_n += 1
                li_count_ok += len(p["line_items"]) == len(truth["line_items"])
                want_amts = [round(float(x["amount"]), 2) for x in truth["line_items"]]
                got_amts = [round(float(x["amount"]), 2) for x in p["line_items"] if x["amount"] is not None]
                rem = list(want_amts)
                for a in got_amts:
                    if a in rem:
                        rem.remove(a)
                        li_tp += 1
                    else:
                        li_fp += 1
                li_fn += len(rem)
            rules = {x["rule"] for x in p["issues"]}
            inj = truth.get("injected_error")
            if inj:
                injected_n += 1
                injected_reviewed += bool(p.get("needs_review"))
            if inj == "total_mismatch":
                err_detect[inj][1] += 1
                err_detect[inj][0] += "total_mismatch" in rules
            elif inj == "line_sum_mismatch":
                err_detect[inj][1] += 1
                err_detect[inj][0] += bool(rules & {"line_item_mismatch", "line_items_sum_mismatch"})
            if "duplicate" in it["tags"]:
                dup_n += 1
                dup_detected += "duplicate_invoice" in rules
            elif not inj and "crossverify_b" not in it["tags"]:
                clean_inv += 1
                arith = {"total_mismatch", "line_item_mismatch", "line_items_sum_mismatch"}
                clean_false_alarm += bool(rules & arith)
        fp += len(preds) - len(used)

    total_fields = sum(v[1] for v in field_hits.values())
    correct_fields = sum(v[0] for v in field_hits.values())
    prec = tp / (tp + fp) if tp + fp else 0
    rec = tp / (tp + fn) if tp + fn else 0
    li_p = li_tp / (li_tp + li_fp) if li_tp + li_fp else 0
    li_r = li_tp / (li_tp + li_fn) if li_tp + li_fn else 0
    return {
        "field_accuracy_overall": correct_fields / total_fields if total_fields else 0,
        "field_accuracy": {f: v[0] / v[1] if v[1] else 0 for f, v in field_hits.items()},
        "field_accuracy_by_variant": {k: v[0] / v[1] if v[1] else 0 for k, v in sorted(by_variant.items())},
        "invoice_detection": {"precision": prec, "recall": rec, "f1": 2 * prec * rec / (prec + rec) if prec + rec else 0,
                              "tp": tp, "fp": fp, "fn": fn},
        "line_items": {"count_exact_rate": li_count_ok / li_count_n if li_count_n else 0,
                       "amount_precision": li_p, "amount_recall": li_r,
                       "amount_f1": 2 * li_p * li_r / (li_p + li_r) if li_p + li_r else 0},
        "validation": {
            "total_mismatch_detected": f"{err_detect['total_mismatch'][0]}/{err_detect['total_mismatch'][1]}",
            "line_sum_mismatch_detected": f"{err_detect['line_sum_mismatch'][0]}/{err_detect['line_sum_mismatch'][1]}",
            "duplicates_detected": f"{dup_detected}/{dup_n}",
            "injected_errors_routed_to_review": f"{injected_reviewed}/{injected_n}",
            "false_arithmetic_alarm_rate_on_clean": clean_false_alarm / clean_inv if clean_inv else 0,
            "clean_invoices": clean_inv,
            "review_rate_all_invoices": review_flags / matched_n if matched_n else 0,
        },
        "documents": {"valid": valid_docs, "valid_processed_ok": valid_ok,
                      "success_rate": valid_ok / valid_docs if valid_docs else 0,
                      "corrupt_or_blank": expected_fail, "corrupt_correctly_failed": expected_fail_ok,
                      "unexpected_failures": errors_per_doc},
        "misses": misses[:200],
    }


def build_report(items: list[dict], docs: dict[str, dict], results: dict[str, dict], wall: float, label: str = "") -> dict:
    """Score API results against the labels and add timing, success and failure rates.
    Shared by the CLI (live stack) and tests/test_golden_eval.py (in-process stack)."""
    sc = score(items, docs, results)
    times = [d["processing_ms"] for d in docs.values() if d.get("processing_ms")]
    per_page = [d["processing_ms"] / d["page_count"] for d in docs.values() if d.get("processing_ms") and d.get("page_count")]
    by_type: dict[str, list[int]] = {}
    for it in items:
        d = docs.get(it["filename"])
        if d and d.get("processing_ms") and not it["expect_failure"]:
            by_type.setdefault(variant_of(it), []).append(d["processing_ms"])
    statuses = [d["status"] for d in docs.values()]
    extractors = sorted({d.get("extractor") for d in docs.values() if d.get("extractor")})
    return {
        "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "label": label,
        "extractors": extractors,
        "dataset": {"files": len(items), "labelled_invoices": sum(len(i["invoices"]) for i in items)},
        **sc,
        "timing": {"batch_wall_clock_s": round(wall, 1), "docs_per_minute": round(len(items) / wall * 60, 1) if wall else None,
                   "avg_ms": round(statistics.mean(times)) if times else None,
                   "p50_ms": round(percentile(times, 0.5)) if times else None,
                   "p95_ms": round(percentile(times, 0.95)) if times else None,
                   "avg_ms_per_page": round(statistics.mean(per_page)) if per_page else None,
                   "avg_ms_by_variant": {k: round(statistics.mean(v)) for k, v in sorted(by_type.items())}},
        "status_counts": {s: statuses.count(s) for s in sorted(set(statuses))},
        "failure_rate_all_docs": statuses.count("failed") / len(statuses) if statuses else 0,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://localhost:8000")
    ap.add_argument("--key", default="dev-api-key-change-me")
    ap.add_argument("--dataset", default=str(HERE / "dataset"))
    ap.add_argument("--n", type=int, default=40, help="single-invoice documents to generate")
    ap.add_argument("--stress", action="store_true", help="also process a 1000-page PDF")
    ap.add_argument("--stress-pages", type=int, default=1000)
    ap.add_argument("--timeout", type=float, default=3600)
    ap.add_argument("--label", default="")
    a = ap.parse_args()

    ds = Path(a.dataset)
    if not (ds / "labels.json").exists():
        print(f"generating dataset in {ds} ...")
        synth.build_dataset(ds, n_single=a.n)
    items = json.loads((ds / "labels.json").read_text())
    cl = Client(a.api, a.key)

    print(f"uploading {len(items)} files ...")
    t0 = time.time()
    # upload in two halves so the duplicate copy always arrives after the original
    first = [i for i in items if i["filename"] not in ("dup_copy.pdf", "line_items_semicolon.csv")]
    second = [i for i in items if i not in first]
    up = cl.upload([ds / i["filename"] for i in first])
    ids = {d["filename"]: d["id"] for d in up["accepted"]}
    cl.wait(list(ids.values()), a.timeout, "batch 1:")
    up2 = cl.upload([ds / i["filename"] for i in second])
    ids.update({d["filename"]: d["id"] for d in up2["accepted"]})
    rejected = up["rejected"] + up2["rejected"]
    cl.wait([ids[i["filename"]] for i in second if i["filename"] in ids], a.timeout, "batch 2:")
    wall = time.time() - t0

    docs, results = {}, {}
    for name, did in ids.items():
        docs[name] = cl.get(f"/documents/{did}")
        results[name] = cl.get(f"/documents/{did}/results")
    for r in rejected:
        docs[r["filename"]] = {"status": "failed", "error": r["reason"], "processing_ms": None, "page_count": None, "file_type": "?"}

    report = build_report(items, docs, results, wall, a.label)

    if a.stress:
        sp = ds / f"stress_{a.stress_pages}_pages.pdf"
        meta = sp.with_suffix(".json")
        if not sp.exists() or not meta.exists():
            pages, n = synth.build_stress_pdf(sp, a.stress_pages)
            meta.write_text(json.dumps({"pages": pages, "invoices": n}))
        n = json.loads(meta.read_text())["invoices"]
        print(f"stress: uploading {sp.name} ...")
        t1 = time.time()
        sd = cl.upload([sp])["accepted"][0]
        cl.wait([sd["id"]], a.timeout, "stress:")
        st_wall = time.time() - t1
        sdoc = cl.get(f"/documents/{sd['id']}")
        sres = cl.get(f"/documents/{sd['id']}/results")
        report["stress"] = {"pages": sdoc["page_count"], "status": sdoc["status"], "wall_clock_s": round(st_wall, 1),
                            "processing_ms": sdoc["processing_ms"],
                            "pages_per_second": round(sdoc["page_count"] / st_wall, 2) if sdoc["page_count"] else None,
                            "invoices_extracted": len(sres["invoices"]), "invoices_expected": n,
                            "fanout_batches": next((e["detail"].get("batches") for e in sdoc["events"] if e["stage"] == "fanout"), None)}

    out = HERE / "results"
    out.mkdir(exist_ok=True)
    tag = (a.label or "+".join(report["extractors"]) or "run").replace("/", "_")
    path = out / f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{tag}.json"
    path.write_text(json.dumps(report, indent=2, default=str))
    print(json.dumps({k: v for k, v in report.items() if k != "misses"}, indent=2, default=str))
    print(f"\nwrote {path}")


if __name__ == "__main__":
    main()
