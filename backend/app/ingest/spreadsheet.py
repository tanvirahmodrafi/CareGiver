"""XLSX / XLS / CSV parsing with pandas. Every sheet becomes one 'page'."""
from __future__ import annotations

import csv
import io
import math
from pathlib import Path

import chardet
import pandas as pd

from app.ingest.types import CorruptFileError, PageResult

MAX_ROWS = 100_000


def _find_header_row(raw: pd.DataFrame) -> int:
    """First row (within the first 20) where most cells are non-empty strings: likely the header."""
    best, best_score = 0, -1.0
    for i in range(min(20, len(raw))):
        row = raw.iloc[i]
        vals = [v for v in row.tolist() if not (v is None or (isinstance(v, float) and math.isnan(v))) and str(v).strip()]
        if not vals:
            continue
        strs = sum(isinstance(v, str) and not _looks_numeric(v) for v in vals)
        score = strs / max(len(row), 1) + 0.01 * len(vals)
        if score > best_score:
            best, best_score = i, score
        if strs >= 2 and strs == len(vals):
            return i
    return best


def _looks_numeric(v: str) -> bool:
    try:
        float(str(v).replace(",", "").replace("$", "").strip())
        return True
    except ValueError:
        return False


def _clean_frame(raw: pd.DataFrame) -> pd.DataFrame:
    raw = raw.dropna(how="all").dropna(axis=1, how="all")
    if raw.empty:
        return raw
    raw = raw.reset_index(drop=True)
    h = _find_header_row(raw)
    headers = []
    for j, v in enumerate(raw.iloc[h].tolist()):
        name = str(v).strip() if v is not None and not (isinstance(v, float) and math.isnan(v)) else f"column_{j + 1}"
        while name in headers:
            name += "_dup"
        headers.append(name)
    df = raw.iloc[h + 1:].copy()
    df.columns = headers
    return df.dropna(how="all").reset_index(drop=True)


def _jsonable(v):
    if v is None:
        return None
    if isinstance(v, float) and math.isnan(v):
        return None
    if isinstance(v, pd.Timestamp):
        return v.date().isoformat() if v.time() == pd.Timestamp(0).time() else v.isoformat()
    if hasattr(v, "item"):
        return v.item()
    return v if isinstance(v, (int, float, str, bool)) else str(v)


def _frame_to_page(df: pd.DataFrame, idx: int, name: str) -> PageResult:
    df = df.head(MAX_ROWS)
    rows = [{k: _jsonable(v) for k, v in rec.items()} for rec in df.to_dict(orient="records")]
    text = f"Sheet: {name}\n" + df.to_csv(index=False)
    return PageResult(page_no=idx, label=name, text=text, tables=rows, meta={"rows": len(rows), "columns": list(df.columns)})


def read_excel(path: str, kind: str) -> list[PageResult]:
    engine = "openpyxl" if kind == "xlsx" else "xlrd"
    try:
        sheets = pd.read_excel(path, sheet_name=None, header=None, engine=engine)
    except Exception as e:
        raise CorruptFileError(f"Cannot read {kind} workbook: {e}") from e
    if not sheets:
        raise CorruptFileError("Workbook has no sheets")
    pages = []
    for i, (name, raw) in enumerate(sheets.items(), start=1):
        df = _clean_frame(raw)
        if df.empty:
            pages.append(PageResult(page_no=i, label=str(name), text=f"Sheet: {name}\n(empty)", tables=[]))
            continue
        pages.append(_frame_to_page(df, i, str(name)))
    return pages


def read_csv(path: str) -> list[PageResult]:
    raw = Path(path).read_bytes()
    if not raw.strip():
        raise CorruptFileError("CSV is empty")
    enc = "utf-8"
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        enc = (chardet.detect(raw[:100_000]) or {}).get("encoding") or "latin-1"
        content = raw.decode(enc, errors="replace")
    try:
        dialect = csv.Sniffer().sniff(content[:20_000], delimiters=",;\t|")
        sep = dialect.delimiter
    except csv.Error:
        sep = ","
    try:
        rawdf = pd.read_csv(io.StringIO(content), sep=sep, header=None, dtype=str, keep_default_na=False,
                            na_values=[""], on_bad_lines="warn", engine="python")
    except Exception as e:
        raise CorruptFileError(f"Cannot parse CSV: {e}") from e
    df = _clean_frame(rawdf)
    page = _frame_to_page(df, 1, Path(path).stem)
    page.meta.update({"encoding": enc, "delimiter": sep})
    return [page]
