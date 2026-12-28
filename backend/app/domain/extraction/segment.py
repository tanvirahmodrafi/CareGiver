"""Split long multi-page documents into per-invoice segments, then pack segments into LLM-sized chunks.

A 1000-page PDF usually holds many invoices. Sending it as one prompt is slow, expensive and
hurts accuracy, so we cut at page boundaries where a new invoice starts and never split an invoice
across chunks (unless a single invoice alone exceeds the chunk budget).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.domain.pages import PageResult

INV_NO_RE = re.compile(
    r"\b(?:invoice|inv|bill|receipt)[ \t]*(?:no\.?|number|num|#|id)[ \t]*[:#.]?[ \t]*([A-Z0-9][A-Z0-9\-/_.]{2,30})"
    r"|\b(?:invoice|receipt)[ \t]*[:#][ \t]*([A-Z0-9][A-Z0-9\-/_.]{2,30})", re.I)
CONT_RE = re.compile(r"\b(?:continued\s+from|cont'?d\s+from|page\s+(?:[2-9]|\d{2,})\s+of\s+\d+)\b", re.I)
TITLE_RE = re.compile(r"^\s*(?:tax\s+)?(?:invoice|receipt|bill)\b", re.I | re.M)


@dataclass
class Segment:
    pages: list[PageResult]

    @property
    def start(self) -> int:
        return self.pages[0].page_no

    @property
    def end(self) -> int:
        return self.pages[-1].page_no

    @property
    def chars(self) -> int:
        return sum(len(p.text) for p in self.pages)


def page_invoice_number(text: str) -> str | None:
    for m in INV_NO_RE.finditer(text[:3000]):
        cand = (m.group(1) or m.group(2)).strip(".-/")
        if any(ch.isdigit() for ch in cand):
            return cand.upper()
    return None


def split_invoices(pages: list[PageResult]) -> list[Segment]:
    segs: list[Segment] = []
    current_no: str | None = None
    for p in pages:
        if p.error or not p.text.strip():
            if segs:
                segs[-1].pages.append(p)
            else:
                segs.append(Segment([p]))
            continue
        no = page_invoice_number(p.text)
        head = "\n".join(p.text.splitlines()[:8])
        is_cont = bool(CONT_RE.search(p.text[:1500]))
        new = not segs
        if not new and not is_cont:
            if no and no != current_no:
                new = True
            elif not no and TITLE_RE.search(head) and current_no is not None:
                new = True
        if new:
            segs.append(Segment([p]))
            current_no = no
        else:
            segs[-1].pages.append(p)
            current_no = current_no or no
    return segs


def render(pages: list[PageResult]) -> str:
    return "\n".join(f"=== PAGE {p.page_no}{' (' + p.label + ')' if p.label else ''} ===\n{p.text}" for p in pages)


def pack_chunks(segments: list[Segment], max_chars: int) -> list[list[PageResult]]:
    chunks: list[list[PageResult]] = []
    cur: list[PageResult] = []
    size = 0
    for seg in segments:
        if seg.chars > max_chars:  # huge single invoice: split by pages
            if cur:
                chunks.append(cur)
                cur, size = [], 0
            part, psize = [], 0
            for p in seg.pages:
                if part and psize + len(p.text) > max_chars:
                    chunks.append(part)
                    part, psize = [], 0
                part.append(p)
                psize += len(p.text)
            if part:
                chunks.append(part)
            continue
        if cur and size + seg.chars > max_chars:
            chunks.append(cur)
            cur, size = [], 0
        cur.extend(seg.pages)
        size += seg.chars
    if cur:
        chunks.append(cur)
    return chunks
