"""Document processing: type detection, PDF text/OCR, images, spreadsheets, corrupted files."""
import io

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from app.domain.pages import CorruptFileError, UnsupportedFileError
from app.infrastructure.ingest import read_all
from app.infrastructure.ingest.detect import detect_file, sniff
from app.infrastructure.ingest.image import ocr_array, read_image
from app.infrastructure.ingest.pdf import page_count, read_pages
from app.infrastructure.ingest.spreadsheet import read_csv, read_excel


@pytest.mark.parametrize("head,name,kind", [
    (b"%PDF-1.7\n", "a.pdf", "pdf"),
    (b"\x89PNG\r\n\x1a\n....", "a.png", "image"),
    (b"\xff\xd8\xff\xe0", "a.jpg", "image"),
    (b"II*\x00", "a.tif", "image"),
    (b"PK\x03\x04", "a.xlsx", "xlsx"),
    (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "a.xls", "xls"),
    (b"a,b\n1,2", "a.csv", "csv"),
])
def test_sniff_by_magic_bytes(head, name, kind):
    assert sniff(head, name)[0] == kind


def test_sniff_ignores_misleading_extension():
    # a PNG renamed to .pdf is detected as an image, not trusted as PDF
    assert sniff(b"\x89PNG\r\n\x1a\nxxxx", "invoice.pdf")[0] == "image"


@pytest.mark.parametrize("head,name,exc", [
    (b"", "a.pdf", CorruptFileError),
    (b"garbage bytes", "a.pdf", CorruptFileError),
    (b"MZ\x90\x00", "evil.exe", UnsupportedFileError),
    (b"PK\x03\x04", "a.zip", UnsupportedFileError),
    (b"a,b\x00\x00", "a.csv", CorruptFileError),
])
def test_sniff_rejects_bad_files(head, name, exc):
    with pytest.raises(exc):
        sniff(head, name)


def test_digital_pdf_uses_text_layer(dataset):
    d, items = dataset
    f = d / "inv_000_digital.pdf"
    pages = read_pages(str(f))
    assert len(pages) == 1 and not pages[0].ocr_used
    assert items["inv_000_digital.pdf"].invoices[0]["invoice_number"] in pages[0].text


def test_scanned_pdf_falls_back_to_ocr(dataset):
    d, items = dataset
    pages = read_pages(str(d / "inv_001_scanned.pdf"))
    assert pages[0].ocr_used and pages[0].ocr_confidence > 60
    assert items["inv_001_scanned.pdf"].invoices[0]["invoice_number"] in pages[0].text


def test_multipage_pdf_page_ranges(dataset):
    d, _ = dataset
    path = str(d / "batch_8_invoices.pdf")
    n = page_count(path)
    assert n >= 8
    part = read_pages(path, 3, 5)
    assert [p.page_no for p in part] == [3, 4, 5]


def test_truncated_pdf_is_corrupt(dataset):
    d, _ = dataset
    with pytest.raises(CorruptFileError):
        read_pages(str(d / "corrupt_truncated.pdf"))


def _text_image(lines, size=(1400, 800)):
    img = Image.new("RGB", size, "white")
    dr = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("DejaVuSans.ttf", 34)
    except OSError:
        try:
            font = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial.ttf", 34)
        except OSError:
            font = ImageFont.load_default(size=34)
    for i, l in enumerate(lines):
        dr.text((60, 60 + i * 90), l, fill="black", font=font)
    return img


def test_ocr_reads_noisy_rotated_image():
    img = _text_image(["INVOICE No: INV-7781", "Total: 1,375.00 USD"]).rotate(3, expand=True, fillcolor="white")
    arr = np.clip(np.array(img).astype(int) + np.random.default_rng(0).normal(0, 25, np.array(img).shape), 0, 255).astype(np.uint8)
    text, conf = ocr_array(arr)
    assert "INV-7781" in text.replace(" ", "")
    assert "1,375.00" in text
    assert conf > 50


def test_ocr_low_resolution_image_is_upscaled():
    small = _text_image(["Subtotal 250.00"], size=(700, 200)).resize((350, 100))
    text, _ = ocr_array(np.array(small))
    assert "250" in text


def test_multiframe_tiff(tmp_path):
    a, b = _text_image(["PAGE ONE 111"]), _text_image(["PAGE TWO 222"])
    p = tmp_path / "multi.tif"
    a.save(p, save_all=True, append_images=[b])
    pages = read_image(str(p))
    assert len(pages) == 2 and "222" in pages[1].text


def test_corrupt_image(tmp_path):
    p = tmp_path / "bad.png"
    p.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 100)
    with pytest.raises(CorruptFileError):
        read_image(str(p))


def test_xlsx_multiple_sheets_and_header_detection(dataset):
    d, items = dataset
    pages = read_excel(str(d / "ap_export.xlsx"), "xlsx")
    assert [p.label for p in pages] == ["Invoices", "Info"]
    inv = pages[0]
    assert "Invoice Number" in inv.meta["columns"]  # title row above header was skipped
    assert len(inv.tables) == len(items["ap_export.xlsx"].invoices)


def test_legacy_xls(dataset):
    d, items = dataset
    pages = read_excel(str(d / "ap_legacy.xls"), "xls")
    assert len(pages[0].tables) == len(items["ap_legacy.xls"].invoices)


def test_csv_delimiter_and_encoding(tmp_path, dataset):
    d, _ = dataset
    p = read_csv(str(d / "line_items_semicolon.csv"))[0]
    assert p.meta["delimiter"] == ";" and "Invoice No" in p.meta["columns"]
    latin = tmp_path / "latin.csv"
    latin.write_bytes("Invoice No,Supplier,Total\nA-1,Café Müller,10.00\n".encode("latin-1"))
    p2 = read_csv(str(latin))[0]
    assert p2.tables[0]["Supplier"] == "Café Müller"


def test_empty_csv_is_corrupt(tmp_path):
    p = tmp_path / "e.csv"
    p.write_text("   \n")
    with pytest.raises(CorruptFileError):
        read_csv(str(p))


def test_fake_xlsx_is_corrupt(tmp_path):
    p = tmp_path / "x.xlsx"
    p.write_bytes(b"PK\x03\x04not-a-real-zip")
    with pytest.raises(CorruptFileError):
        read_excel(str(p), "xlsx")


def test_read_all_dispatch(dataset):
    d, _ = dataset
    assert read_all(str(d / "line_items.csv"), "csv")[0].tables
    assert detect_file(d / "inv_002_png.png")[0] == "image"
