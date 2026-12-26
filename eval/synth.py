"""Synthetic labelled invoice generator.

Produces realistic invoices in every supported format together with exact ground truth, so the
pipeline can be evaluated end-to-end with measured (not estimated) accuracy. Seeded => reproducible.
"""
from __future__ import annotations

import io
import json
import random
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

SUPPLIERS = ["Acme Widgets Ltd", "Northwind Traders", "Globex Corporation", "Initech Solutions", "Umbrella Supplies Inc",
             "Stark Industrial Parts", "Wayne Logistics LLC", "Blue Harbor Foods", "Dhaka Textile Mills", "Contoso Office Supply",
             "Fabrikam Electronics", "Tailspin Toys GmbH", "Pinnacle Print House", "Evergreen Paper Co", "Summit IT Services"]
CUSTOMERS = ["Bright Future School", "Riverside Clinic", "Metro Bank PLC", "Sunrise Hotels", "Green Valley Farms",
             "Orion Software", "City Council Procurement", "Harbor Shipping Ltd", "Maple Retail Group", "Nova Healthcare"]
ITEMS = [("Office chair ergonomic", 85, 240), ("A4 copier paper (box)", 18, 45), ("Laptop stand aluminium", 25, 70),
         ("Consulting services (hour)", 60, 180), ("Printer toner black", 40, 120), ("USB-C docking station", 90, 260),
         ("Cotton fabric roll 50m", 110, 340), ("Cloud hosting - monthly", 150, 900), ("Network switch 24-port", 180, 520),
         ("Cleaning supplies kit", 12, 55), ("Delivery charge", 10, 60), ("Software licence annual", 200, 1500),
         ("Safety helmets", 15, 40), ("LED panel light", 22, 75), ("Training workshop (day)", 400, 1200)]
CURRENCIES = [("USD", "$"), ("EUR", "€"), ("GBP", "£"), ("BDT", "Tk"), ("USD", "$")]
FONT = "Helvetica"
Q = Decimal("0.01")


def money(x) -> Decimal:
    return Decimal(str(x)).quantize(Q, rounding=ROUND_HALF_UP)


@dataclass
class Line:
    description: str
    quantity: int
    unit_price: Decimal
    amount: Decimal


@dataclass
class Inv:
    invoice_number: str
    invoice_date: date
    supplier_name: str
    customer_name: str
    currency: str
    symbol: str
    lines: list[Line]
    tax_rate: Decimal
    subtotal: Decimal = Decimal(0)
    tax: Decimal = Decimal(0)
    total: Decimal = Decimal(0)
    injected_error: str | None = None
    date_format: str = "%Y-%m-%d"

    def truth(self) -> dict:
        return {
            "invoice_number": self.invoice_number,
            "invoice_date": self.invoice_date.isoformat(),
            "supplier_name": self.supplier_name,
            "customer_name": self.customer_name,
            "subtotal": str(self.subtotal), "tax": str(self.tax), "total": str(self.total),
            "currency": self.currency,
            "line_items": [{"description": l.description, "quantity": l.quantity, "unit_price": str(l.unit_price),
                            "amount": str(l.amount)} for l in self.lines],
            "injected_error": self.injected_error,
        }


def make_invoice(rng: random.Random, idx: int, n_lines: int | None = None, error: str | None = None) -> Inv:
    cur, sym = rng.choice(CURRENCIES)
    prefix = rng.choice(["INV", "INV-", "SI", "BILL", "TX"])
    num = f"{prefix}{'-' if not prefix.endswith('-') else ''}{rng.randint(2023, 2025)}-{idx:05d}"
    d = date(2024, 1, 1) + timedelta(days=rng.randint(0, 600))
    lines = []
    for desc, lo, hi in rng.sample(ITEMS, n_lines or rng.randint(1, 6)):
        q = rng.randint(1, 12)
        up = money(rng.uniform(lo, hi))
        lines.append(Line(desc, q, up, money(up * q)))
    inv = Inv(num, d, rng.choice(SUPPLIERS), rng.choice(CUSTOMERS), cur, sym, lines,
              Decimal(rng.choice(["0", "5", "7.5", "10", "15", "20"])),
              date_format=rng.choice(["%Y-%m-%d", "%d %b %Y", "%B %d, %Y", "%d/%m/%Y" if d.day > 12 else "%Y-%m-%d"]))
    inv.subtotal = sum((l.amount for l in lines), Decimal(0))
    inv.tax = money(inv.subtotal * inv.tax_rate / 100)
    inv.total = inv.subtotal + inv.tax
    if error == "total_mismatch":       # printed total is wrong -> validator must flag it
        inv.total = inv.total + money(rng.choice([10, 25.5, 100]))
        inv.injected_error = error
    elif error == "line_sum_mismatch":  # a line amount does not equal qty × price
        inv.lines[0].amount = inv.lines[0].amount + money(5)
        inv.injected_error = error
    return inv


def fmt(inv: Inv, v: Decimal) -> str:
    return f"{inv.symbol}{v:,.2f}" if inv.symbol != "Tk" else f"Tk {v:,.2f}"


# ---------------------------------------------------------------- PDF rendering
def draw_invoice(c: canvas.Canvas, inv: Inv, layout: int = 0, pages: int = 1):
    W, H = A4
    labels = [("Invoice No:", "Invoice Date:", "Bill To:", "Subtotal", "Tax", "Total"),
              ("Invoice #", "Date of Issue", "Customer:", "Sub-total", "VAT", "Amount Due"),
              ("Invoice Number:", "Issue Date:", "Billed To:", "Subtotal", "Sales Tax", "Grand Total")][layout % 3]
    per_page = max(1, -(-len(inv.lines) // pages))
    chunks = [inv.lines[i:i + per_page] for i in range(0, len(inv.lines), per_page)] or [[]]
    for pi, chunk in enumerate(chunks):
        y = H - 25 * mm
        c.setFont(FONT + "-Bold", 16)
        c.drawString(20 * mm, y, inv.supplier_name)
        c.setFont(FONT, 9)
        c.drawString(20 * mm, y - 6 * mm, f"{random.Random(inv.invoice_number).randint(10, 999)} Commerce Street, Business District")
        c.setFont(FONT + "-Bold", 20)
        c.drawRightString(W - 20 * mm, y, "INVOICE" if layout != 2 else "TAX INVOICE")
        c.setFont(FONT, 10)
        c.drawRightString(W - 20 * mm, y - 8 * mm, f"{labels[0]} {inv.invoice_number}")
        c.drawRightString(W - 20 * mm, y - 13 * mm, f"{labels[1]} {inv.invoice_date.strftime(inv.date_format)}")
        if pages > 1:
            c.drawRightString(W - 20 * mm, y - 18 * mm, f"Page {pi + 1} of {len(chunks)}")
        y -= 30 * mm
        c.setFont(FONT + "-Bold", 10)
        c.drawString(20 * mm, y, labels[2])
        c.setFont(FONT, 10)
        c.drawString(20 * mm, y - 5 * mm, inv.customer_name)
        y -= 18 * mm
        c.setFillColor(colors.HexColor("#eeeeee"))
        c.rect(18 * mm, y - 2 * mm, W - 36 * mm, 7 * mm, fill=1, stroke=0)
        c.setFillColor(colors.black)
        c.setFont(FONT + "-Bold", 10)
        c.drawString(20 * mm, y, "Description")
        c.drawRightString(120 * mm, y, "Qty")
        c.drawRightString(155 * mm, y, "Unit Price")
        c.drawRightString(W - 20 * mm, y, "Amount")
        c.setFont(FONT, 10)
        for l in chunk:
            y -= 7 * mm
            c.drawString(20 * mm, y, l.description)
            c.drawRightString(120 * mm, y, str(l.quantity))
            c.drawRightString(155 * mm, y, f"{l.unit_price:,.2f}")
            c.drawRightString(W - 20 * mm, y, f"{l.amount:,.2f}")
        if pi == len(chunks) - 1:
            y -= 14 * mm
            for lab, val in ((labels[3], inv.subtotal), (f"{labels[4]} ({inv.tax_rate}%)", inv.tax), (labels[5], inv.total)):
                c.setFont(FONT + ("-Bold" if lab == labels[5] else ""), 10)
                c.drawRightString(155 * mm, y, lab)
                c.drawRightString(W - 20 * mm, y, fmt(inv, val))
                y -= 6 * mm
            c.setFont(FONT, 9)
            c.drawString(20 * mm, 20 * mm, f"All amounts in {inv.currency}. Payment due within 30 days.")
        else:
            c.setFont(FONT, 9)
            c.drawString(20 * mm, 20 * mm, "Continued on next page")
        c.showPage()


def pdf_bytes(invs: list[Inv], rng: random.Random, multipage_prob: float = 0.0) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    for inv in invs:
        pages = 2 if (len(inv.lines) >= 4 and rng.random() < multipage_prob) else 1
        draw_invoice(c, inv, layout=rng.randint(0, 2), pages=pages)
    c.save()
    return buf.getvalue()


def degrade(img: Image.Image, rng: random.Random, level: str = "scan") -> Image.Image:
    img = img.convert("L")
    angle = rng.uniform(-2.5, 2.5) if level == "scan" else rng.uniform(-4, 4)
    img = img.rotate(angle, expand=True, fillcolor=255, resample=Image.BICUBIC)
    arr = np.array(img).astype(np.int16)
    sigma = 12 if level == "scan" else 22
    arr = np.clip(arr + np.random.default_rng(rng.randint(0, 10**6)).normal(0, sigma, arr.shape), 0, 255).astype(np.uint8)
    img = Image.fromarray(arr)
    if level == "photo":
        img = img.filter(ImageFilter.GaussianBlur(0.8))
        # uneven lighting
        grad = np.linspace(0.75, 1.0, img.width)[None, :]
        img = Image.fromarray(np.clip(np.array(img) * grad, 0, 255).astype(np.uint8))
    return img


def rasterize(pdf: bytes, dpi: int) -> list[Image.Image]:
    import pymupdf
    out = []
    with pymupdf.open(stream=pdf, filetype="pdf") as d:
        for p in d:
            pix = p.get_pixmap(dpi=dpi)
            out.append(Image.frombytes("RGB", (pix.width, pix.height), pix.samples))
    return out


def images_to_pdf(imgs: list[Image.Image]) -> bytes:
    buf = io.BytesIO()
    imgs[0].convert("RGB").save(buf, format="PDF", save_all=True, append_images=[i.convert("RGB") for i in imgs[1:]], resolution=200)
    return buf.getvalue()


# ---------------------------------------------------------------- spreadsheets
def header_rows(invs: list[Inv]) -> list[dict]:
    return [{"Invoice Number": i.invoice_number, "Invoice Date": i.invoice_date.isoformat(), "Supplier": i.supplier_name,
             "Customer": i.customer_name, "Subtotal": float(i.subtotal), "Tax": float(i.tax), "Total": float(i.total),
             "Currency": i.currency} for i in invs]


def line_rows(invs: list[Inv]) -> list[dict]:
    return [{"Invoice No": i.invoice_number, "Date": i.invoice_date.isoformat(), "Vendor": i.supplier_name, "Customer": i.customer_name,
             "Description": l.description, "Qty": l.quantity, "Unit Price": float(l.unit_price), "Amount": float(l.amount),
             "Currency": i.currency, "Invoice Total": float(i.total), "Tax": float(i.tax), "Subtotal": float(i.subtotal)}
            for i in invs for l in i.lines]


def xlsx_bytes(invs: list[Inv]) -> bytes:
    import pandas as pd
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        # a title row above the header exercises header-row detection
        df = pd.DataFrame(header_rows(invs))
        pd.DataFrame([["Accounts payable export"]]).to_excel(w, sheet_name="Invoices", index=False, header=False)
        df.to_excel(w, sheet_name="Invoices", index=False, startrow=2)
        pd.DataFrame([{"Note": "Exported from ERP", "Rows": len(invs)}]).to_excel(w, sheet_name="Info", index=False)
    return buf.getvalue()


def xls_bytes(invs: list[Inv]) -> bytes:
    import xlwt
    wb = xlwt.Workbook()
    ws = wb.add_sheet("Invoices")
    rows = header_rows(invs)
    for j, k in enumerate(rows[0].keys()):
        ws.write(0, j, k)
    for i, r in enumerate(rows, start=1):
        for j, v in enumerate(r.values()):
            ws.write(i, j, v)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def csv_bytes(invs: list[Inv], sep: str = ",") -> bytes:
    import pandas as pd
    return pd.DataFrame(line_rows(invs)).to_csv(index=False, sep=sep).encode("utf-8")


# ---------------------------------------------------------------- dataset
@dataclass
class Item:
    filename: str
    kind: str
    tags: list[str]
    expect_failure: bool = False
    invoices: list[dict] = field(default_factory=list)


def build_dataset(out: Path, seed: int = 7, n_single: int = 40) -> list[Item]:
    rng = random.Random(seed)
    random.seed(seed)
    out.mkdir(parents=True, exist_ok=True)
    items: list[Item] = []
    idx = 0

    def nxt(**kw):
        nonlocal idx
        idx += 1
        return make_invoice(rng, idx, **kw)

    def write(name: str, data: bytes, kind: str, invs: list[Inv], tags: list[str], fail: bool = False, no_lines: bool = False):
        (out / name).write_bytes(data)
        truth = [i.truth() for i in invs]
        if no_lines:  # header-level exports carry no line items: they are not scored
            for t in truth:
                t["line_items"] = None
        items.append(Item(name, kind, tags, fail, truth))

    for k in range(n_single):
        # modulus 6 vs variant modulus 5 spreads injected errors across every input variant
        err = "total_mismatch" if k % 6 == 1 else ("line_sum_mismatch" if k % 6 == 4 else None)
        inv = nxt(error=err)
        variant = ["digital_pdf", "scanned_pdf", "png", "jpg", "tiff"][k % 5]
        pdf = pdf_bytes([inv], rng)
        tags = [variant] + ([err] if err else [])
        if variant == "digital_pdf":
            write(f"inv_{k:03d}_digital.pdf", pdf, "pdf", [inv], tags)
        elif variant == "scanned_pdf":
            imgs = [degrade(im, rng, "scan") for im in rasterize(pdf, 200)]
            write(f"inv_{k:03d}_scanned.pdf", images_to_pdf(imgs), "pdf", [inv], tags)
        else:
            im = degrade(rasterize(pdf, 170 if variant != "tiff" else 200)[0], rng, "photo" if variant == "jpg" else "scan")
            buf = io.BytesIO()
            if variant == "png":
                im.save(buf, format="PNG")
            elif variant == "jpg":
                im.convert("RGB").save(buf, format="JPEG", quality=70)
            else:
                im.save(buf, format="TIFF", compression="tiff_lzw")
            write(f"inv_{k:03d}_{variant}.{ 'tif' if variant == 'tiff' else variant}", buf.getvalue(), "image", [inv], tags)

    # multi-invoice PDF (some invoices span 2 pages)
    batch = [nxt(n_lines=rng.randint(2, 6)) for _ in range(8)]
    write("batch_8_invoices.pdf", pdf_bytes(batch, rng, multipage_prob=0.6), "pdf", batch, ["multi_invoice_pdf"])

    # spreadsheets
    xinv = [nxt() for _ in range(10)]
    write("ap_export.xlsx", xlsx_bytes(xinv), "xlsx", xinv, ["xlsx", "multi_sheet"], no_lines=True)
    linv = [nxt() for _ in range(5)]
    write("ap_legacy.xls", xls_bytes(linv), "xls", linv, ["xls"], no_lines=True)
    cinv = [nxt() for _ in range(6)]
    write("line_items.csv", csv_bytes(cinv), "csv", cinv, ["csv", "line_level"])
    write("line_items_semicolon.csv", csv_bytes(cinv[:3], sep=";"), "csv", cinv[:3], ["csv", "semicolon", "duplicate"])

    # duplicate document (same invoice, different file name)
    dup = nxt()
    p = pdf_bytes([dup], rng)
    write("dup_original.pdf", p, "pdf", [dup], ["digital_pdf"])
    write("dup_copy.pdf", pdf_bytes([dup], rng), "pdf", [dup], ["digital_pdf", "duplicate"])

    # cross-verification pair: PDF vs Excel with one disagreeing total
    cv = [nxt() for _ in range(3)]
    write("crossverify_invoices.pdf", pdf_bytes(cv, rng), "pdf", cv, ["crossverify_a"])
    import copy
    cv_b = copy.deepcopy(cv)
    cv_b[1].total = cv_b[1].total + Decimal("50.00")
    write("crossverify_ledger.xlsx", xlsx_bytes(cv_b), "xlsx", cv_b, ["crossverify_b"], no_lines=True)

    # corrupted / invalid files
    write("corrupt_truncated.pdf", pdf_bytes([nxt()], rng)[:400], "pdf", [], ["corrupt"], fail=True)
    write("corrupt_random.png", bytes(rng.getrandbits(8) for _ in range(2048)), "image", [], ["corrupt"], fail=True)
    write("corrupt_fake.xlsx", b"this is not really a spreadsheet", "xlsx", [], ["corrupt"], fail=True)
    write("empty.csv", b"", "csv", [], ["corrupt", "empty"], fail=True)
    blank = Image.new("RGB", (1200, 1600), "white")
    buf = io.BytesIO(); blank.save(buf, format="PNG")
    write("blank_page.png", buf.getvalue(), "image", [], ["blank"], fail=True)

    (out / "labels.json").write_text(json.dumps([asdict(i) for i in items], indent=2))
    return items


def build_stress_pdf(path: Path, pages_target: int = 1000, seed: int = 11) -> tuple[int, int]:
    """~1000-page digital PDF with many invoices (1-2 pages each) for throughput measurement."""
    rng = random.Random(seed)
    random.seed(seed)
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    pages, n = 0, 0
    while pages < pages_target:
        n += 1
        inv = make_invoice(rng, 50000 + n, n_lines=rng.randint(2, 6))
        np_ = 2 if (len(inv.lines) >= 4 and rng.random() < 0.5 and pages + 2 <= pages_target) else 1
        draw_invoice(c, inv, layout=rng.randint(0, 2), pages=np_)
        pages += np_
    c.save()
    path.write_bytes(buf.getvalue())
    return pages, n


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path(__file__).parent / "dataset"))
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--stress", action="store_true")
    a = ap.parse_args()
    items = build_dataset(Path(a.out), n_single=a.n)
    print(f"wrote {len(items)} files, {sum(len(i.invoices) for i in items)} labelled invoices -> {a.out}")
    if a.stress:
        pages, n = build_stress_pdf(Path(a.out) / "stress_1000_pages.pdf")
        print(f"stress PDF: {pages} pages, {n} invoices")
