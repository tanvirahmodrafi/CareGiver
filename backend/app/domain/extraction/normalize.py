"""Parsing / normalisation helpers for amounts, dates, currencies."""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation

from dateutil import parser as dparser

SYMBOL_TO_ISO = {"$": "USD", "US$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY", "₹": "INR", "৳": "BDT", "Tk": "BDT",
                 "A$": "AUD", "C$": "CAD", "CHF": "CHF", "R$": "BRL", "₩": "KRW", "₽": "RUB", "S$": "SGD"}
ISO_CODES = {"USD", "EUR", "GBP", "JPY", "INR", "BDT", "AUD", "CAD", "CHF", "CNY", "SGD", "AED", "SAR", "BRL", "KRW",
             "RUB", "MXN", "NZD", "HKD", "SEK", "NOK", "DKK", "PLN", "ZAR", "TRY", "THB", "MYR", "IDR", "PHP", "PKR",
             "LKR", "NPR", "EGP", "NGN", "KES", "QAR", "KWD", "OMR", "BHD", "CZK", "HUF", "ILS", "TWD", "VND"}

_AMOUNT_RE = re.compile(r"[-(]?\s*(?:[A-Z]{3}\s*)?[$€£¥₹৳]?\s*\d[\d,.\s']*\d|\d")


def parse_amount(v) -> Decimal | None:
    """'1,234.56' / '1.234,56' / '(12.00)' / '$ 1 234' -> Decimal. None if not a number."""
    if v is None:
        return None
    if isinstance(v, (int, float, Decimal)):
        try:
            d = Decimal(str(v))
            return d if d.is_finite() else None
        except InvalidOperation:
            return None
    s = str(v).strip()
    if not s:
        return None
    neg = s.startswith("(") and s.endswith(")") or s.startswith("-")
    s = re.sub(r"[^\d,.']", "", s).replace("'", "")
    if not s or not re.search(r"\d", s):
        return None
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):   # 1.234,56 (EU)
            s = s.replace(".", "").replace(",", ".")
        else:                             # 1,234.56
            s = s.replace(",", "")
    elif "," in s:
        parts = s.split(",")
        if len(parts[-1]) == 2 and len(parts) == 2:  # 12,50 -> decimal comma
            s = s.replace(",", ".")
        else:
            s = s.replace(",", "")
    elif s.count(".") > 1:  # 1.234.567
        s = s.replace(".", "")
    try:
        d = Decimal(s)
    except InvalidOperation:
        return None
    return -d if neg else d


def parse_date(v, dayfirst: bool | None = None) -> tuple[date | None, bool]:
    """Returns (date, ambiguous). ambiguous=True when day/month order could not be determined."""
    if v is None or v == "":
        return None, False
    if isinstance(v, date):
        return v, False
    s = str(v).strip()
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        try:
            return date(int(m[1]), int(m[2]), int(m[3])), False
        except ValueError:
            return None, False
    ambiguous = False
    m = re.match(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})$", s)
    if m and dayfirst is None:
        a, b = int(m[1]), int(m[2])
        if a > 12:
            dayfirst = True
        elif b > 12:
            dayfirst = False
        elif a != b:
            ambiguous = True
            dayfirst = False
    try:
        return dparser.parse(s, dayfirst=bool(dayfirst), fuzzy=False).date(), ambiguous
    except (ValueError, OverflowError, TypeError):
        return None, False


def normalize_currency(v: str | None, text: str = "") -> str | None:
    if v:
        u = v.strip().upper()
        if u in ISO_CODES:
            return u
        if v.strip() in SYMBOL_TO_ISO:
            return SYMBOL_TO_ISO[v.strip()]
        return None
    return None


def detect_currency(text: str) -> tuple[str | None, float]:
    codes = re.findall(r"\b([A-Z]{3})\b", text)
    hits = [c for c in codes if c in ISO_CODES]
    if hits:
        return max(set(hits), key=hits.count), 0.9
    for sym in sorted(SYMBOL_TO_ISO, key=len, reverse=True):
        if sym in text and not sym.isalpha():
            # bare "$" is ambiguous (USD/CAD/AUD...) -> lower confidence
            return SYMBOL_TO_ISO[sym], 0.6 if sym == "$" else 0.8
    return None, 0.0


def norm_text(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip().lower()
