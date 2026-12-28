"""Keyword (Postgres full-text), semantic (pgvector cosine) and hybrid (reciprocal rank fusion) search."""
from __future__ import annotations

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.infrastructure.db.models import Document, Invoice
from app.infrastructure.embeddings import embed

RRF_K = 60


def _filters(f: dict) -> tuple[str, dict]:
    clauses, params = [], {}
    if f.get("status"):
        clauses.append("d.status = :status")
        params["status"] = f["status"]
    if f.get("supplier"):
        clauses.append("EXISTS (SELECT 1 FROM invoices i WHERE i.document_id = d.id AND i.supplier_name ILIKE :supplier)")
        params["supplier"] = f"%{f['supplier']}%"
    if f.get("invoice_number"):
        clauses.append("EXISTS (SELECT 1 FROM invoices i WHERE i.document_id = d.id AND i.invoice_number ILIKE :invno)")
        params["invno"] = f"%{f['invoice_number']}%"
    if f.get("date_from"):
        clauses.append("EXISTS (SELECT 1 FROM invoices i WHERE i.document_id = d.id AND i.invoice_date >= :dfrom)")
        params["dfrom"] = f["date_from"]
    if f.get("date_to"):
        clauses.append("EXISTS (SELECT 1 FROM invoices i WHERE i.document_id = d.id AND i.invoice_date <= :dto)")
        params["dto"] = f["date_to"]
    if f.get("min_total") is not None:
        clauses.append("EXISTS (SELECT 1 FROM invoices i WHERE i.document_id = d.id AND i.total >= :mint)")
        params["mint"] = f["min_total"]
    if f.get("max_total") is not None:
        clauses.append("EXISTS (SELECT 1 FROM invoices i WHERE i.document_id = d.id AND i.total <= :maxt)")
        params["maxt"] = f["max_total"]
    if f.get("needs_review") is not None:
        clauses.append(("" if f["needs_review"] else "NOT ") +
                       "EXISTS (SELECT 1 FROM invoices i WHERE i.document_id = d.id AND i.needs_review)")
    if f.get("file_type"):
        clauses.append("d.file_type = :ftype")
        params["ftype"] = f["file_type"]
    return (" AND " + " AND ".join(clauses)) if clauses else "", params


def keyword(db: Session, q: str, limit: int = 20, **filters) -> list[dict]:
    where, params = _filters(filters)
    sql = f"""
        SELECT p.document_id, p.page_no, ts_rank_cd(p.tsv, query) AS score,
               ts_headline('english', p.text, query, 'MaxFragments=2,MaxWords=25,MinWords=8,StartSel=<<,StopSel=>>') AS snippet
        FROM pages p JOIN documents d ON d.id = p.document_id, websearch_to_tsquery('english', :q) query
        WHERE p.tsv @@ query {where}
        ORDER BY score DESC LIMIT :lim"""
    rows = db.execute(text(sql), {"q": q, "lim": limit * 3, **params}).mappings().all()
    if not rows:  # fall back to substring match (invoice numbers, codes that the stemmer splits)
        sql = f"""SELECT p.document_id, p.page_no, 0.01 AS score, substring(p.text from greatest(position(lower(:q) in lower(p.text)) - 60, 1) for 200) AS snippet
                  FROM pages p JOIN documents d ON d.id = p.document_id WHERE p.text ILIKE :like {where} LIMIT :lim"""
        rows = db.execute(text(sql), {"q": q, "like": f"%{q}%", "lim": limit * 3, **params}).mappings().all()
    return [dict(r) for r in rows]


def semantic(db: Session, q: str, limit: int = 20, **filters) -> list[dict]:
    vec = embed([q], query=True)
    if not vec:
        return []
    where, params = _filters(filters)
    sql = f"""
        SELECT p.document_id, p.page_no, 1 - (p.embedding <=> CAST(:v AS vector)) AS score, left(p.text, 240) AS snippet
        FROM pages p JOIN documents d ON d.id = p.document_id
        WHERE p.embedding IS NOT NULL {where}
        ORDER BY p.embedding <=> CAST(:v AS vector) LIMIT :lim"""
    rows = db.execute(text(sql), {"v": str(vec[0]), "lim": limit * 3, **params}).mappings().all()
    return [dict(r) for r in rows]


def _group(rows: list[dict]) -> dict:
    best: dict = {}
    for r in rows:
        k = r["document_id"]
        if k not in best or r["score"] > best[k]["score"]:
            best[k] = r
    return best


def search(db: Session, q: str, mode: str = "hybrid", limit: int = 20, **filters) -> list[dict]:
    if mode == "keyword":
        ranked = sorted(_group(keyword(db, q, limit, **filters)).values(), key=lambda r: -r["score"])
        out = [{**r, "match": "keyword"} for r in ranked]
    elif mode == "semantic":
        ranked = sorted(_group(semantic(db, q, limit, **filters)).values(), key=lambda r: -r["score"])
        out = [{**r, "match": "semantic"} for r in ranked]
    else:
        kw = sorted(_group(keyword(db, q, limit, **filters)).values(), key=lambda r: -r["score"])
        se = sorted(_group(semantic(db, q, limit, **filters)).values(), key=lambda r: -r["score"])
        fused: dict = {}
        for lst, tag in ((kw, "keyword"), (se, "semantic")):
            for rank, r in enumerate(lst):
                e = fused.setdefault(r["document_id"], {**r, "score": 0.0, "match": []})
                e["score"] += 1.0 / (RRF_K + rank + 1)
                e["match"].append(tag)
                if tag == "keyword":
                    e["snippet"], e["page_no"] = r["snippet"], r["page_no"]
        out = sorted(fused.values(), key=lambda r: -r["score"])
        for o in out:
            o["match"] = "+".join(o["match"])
    return out[:limit]


def search_documents(db: Session, q: str, mode: str, limit: int, **filters) -> list[dict]:
    """Run a search and attach the document and its first invoices to every hit."""
    hits = search(db, q, mode, limit, **filters)
    out = []
    for h in hits:
        doc = db.get(Document, h["document_id"])
        invs = db.scalars(select(Invoice).where(Invoice.document_id == doc.id).limit(5)).all()
        out.append({
            "document_id": doc.id, "filename": doc.filename, "page_no": h["page_no"], "score": float(h["score"]),
            "snippet": h["snippet"] or "", "match": h["match"], "status": doc.status.value,
            "invoices": [{"id": str(i.id), "invoice_number": i.invoice_number, "supplier_name": i.supplier_name,
                          "total": str(i.total) if i.total is not None else None, "currency": i.currency} for i in invs],
        })
    return out
