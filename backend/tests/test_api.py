"""API endpoints + full pipeline (eager Celery, real Postgres/pgvector)."""
import uuid

from tests.conftest import upload


def test_health_and_auth(client):
    assert client.get("/health").json() == {"status": "ok"}
    r = client.get("/api/documents", headers={"X-API-Key": "wrong"})
    assert r.status_code == 401


def test_upload_mixed_batch_end_to_end(client, dataset):
    d, items = dataset
    names = ["inv_000_digital.pdf", "inv_001_scanned.pdf", "inv_002_png.png", "ap_export.xlsx", "line_items.csv",
             "corrupt_truncated.pdf", "empty.csv"]
    res = upload(client, *[d / n for n in names])
    by_name = {a["filename"]: a for a in res["accepted"]}
    assert set(by_name) == set(names)
    # empty file is caught at upload time
    assert by_name["empty.csv"]["status"] == "failed"

    docs = {x["filename"]: x for x in client.get("/api/documents", params={"limit": 50}).json()["items"]}
    for n in ["inv_000_digital.pdf", "inv_001_scanned.pdf", "inv_002_png.png", "ap_export.xlsx", "line_items.csv"]:
        assert docs[n]["status"] in ("extracted", "needs_review"), (n, docs[n])
        assert docs[n]["progress"] == 1.0
        assert docs[n]["invoice_count"] == len(items[n].invoices)
    assert docs["corrupt_truncated.pdf"]["status"] == "failed"
    assert "CorruptFileError" in docs["corrupt_truncated.pdf"]["error"]

    did = docs["inv_000_digital.pdf"]["id"]
    detail = client.get(f"/api/documents/{did}").json()
    stages = [e["stage"] for e in detail["events"]]
    assert {"upload", "start", "extract", "validate", "done"} <= set(stages)
    results = client.get(f"/api/documents/{did}/results").json()
    inv = results["invoices"][0]
    truth = items["inv_000_digital.pdf"].invoices[0]
    assert inv["invoice_number"] == truth["invoice_number"]
    assert float(inv["total"]) == float(truth["total"])
    pages = client.get(f"/api/documents/{did}/pages").json()
    assert pages and pages[0]["page_no"] == 1
    st = client.get(f"/api/documents/{did}/status").json()
    assert st["progress"] == 1.0


def test_rejects_unsupported_files(client, tmp_path):
    p = tmp_path / "malware.exe"
    p.write_bytes(b"MZ\x90\x00")
    q = tmp_path / "notes.zip"
    q.write_bytes(b"PK\x03\x04")
    r = client.post("/api/documents", files=[("files", (p.name, p.read_bytes())), ("files", (q.name, q.read_bytes()))])
    assert r.status_code == 202
    assert r.json()["accepted"] == [] and len(r.json()["rejected"]) == 2


def test_filename_is_sanitised(client, dataset):
    d, _ = dataset
    r = client.post("/api/documents", files=[("files", ("../../etc/passwd.pdf", (d / "inv_000_digital.pdf").read_bytes()))])
    assert r.json()["accepted"][0]["filename"] == "passwd.pdf"


def test_validation_flags_and_manual_correction(client, dataset):
    d, items = dataset
    # inv_003 carries an injected total mismatch
    name = next(n for n, i in items.items() if "total_mismatch" in i.tags)
    doc = upload(client, d / name)["accepted"][0]
    res = client.get(f"/api/documents/{doc['id']}/results").json()
    inv = res["invoices"][0]
    assert inv["needs_review"] is True
    assert any(i["rule"] == "total_mismatch" for i in inv["issues"])
    queue = client.get("/api/review-queue").json()
    assert any(q["invoice_id"] == inv["id"] for q in queue)

    # reviewer fixes the total -> validation re-runs, audit trail recorded
    fixed_total = str(round(float(inv["subtotal"]) + float(inv["tax"]), 2))
    r = client.patch(f"/api/invoices/{inv['id']}", json={"fields": {"total": fixed_total}, "user": "alice", "mark_reviewed": True})
    assert r.status_code == 200, r.text
    after = r.json()
    assert not any(i["rule"] == "total_mismatch" for i in after["issues"])
    assert after["corrections"][0]["field"] == "total" and after["corrections"][0]["user"] == "alice"
    assert after["reviewed"] is True

    bad = client.patch(f"/api/invoices/{inv['id']}", json={"fields": {"total": "lots"}})
    assert bad.status_code == 422
    bad2 = client.patch(f"/api/invoices/{inv['id']}", json={"fields": {"id": "x"}})
    assert bad2.status_code == 422


def test_duplicate_detection(client, dataset):
    d, _ = dataset
    a = upload(client, d / "dup_original.pdf")["accepted"][0]
    # re-rendered copy of the same invoice: different bytes, same invoice -> invoice-level duplicate
    b = upload(client, d / "dup_copy.pdf")["accepted"][0]
    assert b["duplicate_of"] is None
    # identical bytes uploaded again -> file-level duplicate
    c = upload(client, d / "dup_original.pdf")["accepted"][0]
    assert c["duplicate_of"] == a["id"]
    inv_b = client.get(f"/api/documents/{b['id']}/results").json()["invoices"][0]
    assert any(i["rule"] == "duplicate_invoice" for i in inv_b["issues"])
    assert inv_b["needs_review"]


def test_reprocess_failed(client, dataset):
    d, _ = dataset
    doc = upload(client, d / "corrupt_truncated.pdf")["accepted"][0]
    assert client.get(f"/api/documents/{doc['id']}").json()["status"] == "failed"
    r = client.post("/api/documents/reprocess-failed")
    assert doc["id"] in r.json()["requeued"]
    detail = client.get(f"/api/documents/{doc['id']}").json()
    assert detail["attempts"] == 2 and detail["status"] == "failed"
    assert sum(e["stage"] == "reprocess" for e in detail["events"]) == 1
    r = client.post(f"/api/documents/{doc['id']}/reprocess")
    assert r.status_code == 202


def test_search_keyword_semantic_hybrid_and_filters(client, dataset):
    d, items = dataset
    upload(client, d / "inv_000_digital.pdf", d / "ap_export.xlsx", d / "line_items.csv")
    t = items["inv_000_digital.pdf"].invoices[0]
    kw = client.get("/api/search", params={"q": t["supplier_name"], "mode": "keyword"}).json()
    assert any(h["filename"] == "inv_000_digital.pdf" for h in kw)
    by_no = client.get("/api/search", params={"q": t["invoice_number"], "mode": "keyword"}).json()
    assert by_no and by_no[0]["filename"] in ("inv_000_digital.pdf",)
    sem = client.get("/api/search", params={"q": "toner paper office supplies invoice", "mode": "semantic"}).json()
    assert sem and all(h["match"] == "semantic" for h in sem)
    hy = client.get("/api/search", params={"q": t["supplier_name"]}).json()
    assert hy[0]["match"].startswith("keyword")
    filt = client.get("/api/search", params={"q": t["supplier_name"], "mode": "keyword", "file_type": "csv"}).json()
    assert all(h["filename"].endswith(".csv") for h in filt)
    lst = client.get("/api/documents", params={"q": t["invoice_number"]}).json()
    assert lst["total"] >= 1


def test_crossverify_pdf_vs_excel(client, dataset):
    d, items = dataset
    a = upload(client, d / "crossverify_invoices.pdf")["accepted"][0]
    b = upload(client, d / "crossverify_ledger.xlsx")["accepted"][0]
    r = client.post("/api/crossverify", json={"document_a": a["id"], "document_b": b["id"]}).json()
    assert r["summary"]["match"] + r["summary"]["mismatch"] == 3
    mism = [x for x in r["results"] if x["status"] == "mismatch"]
    assert len(mism) == 1
    assert any(f["field"] == "total" and not f["match"] for f in mism[0]["fields"])


def test_not_found_and_stats(client):
    assert client.get(f"/api/documents/{uuid.uuid4()}").status_code == 404
    assert client.patch(f"/api/invoices/{uuid.uuid4()}", json={"fields": {}}).status_code == 404
    s = client.get("/api/stats").json()
    assert "failure_rate" in s


def test_file_download_headers(client, dataset):
    d, _ = dataset
    doc = upload(client, d / "inv_000_digital.pdf")["accepted"][0]
    r = client.get(f"/api/documents/{doc['id']}/file")
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert r.headers["x-content-type-options"] == "nosniff"
