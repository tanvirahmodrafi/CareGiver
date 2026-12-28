"""File type detection from magic bytes (never trust the extension alone)."""
from pathlib import Path

from app.domain.pages import CorruptFileError, UnsupportedFileError

MIME = {
    "pdf": "application/pdf",
    "png": "image/png",
    "jpg": "image/jpeg",
    "tiff": "image/tiff",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "xls": "application/vnd.ms-excel",
    "csv": "text/csv",
}
ALLOWED_EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".xlsx", ".xls", ".csv"}


def sniff(head: bytes, filename: str = "") -> tuple[str, str]:
    """Return (kind, subtype) where kind in pdf|image|xlsx|xls|csv."""
    ext = Path(filename).suffix.lower()
    if not head:
        raise CorruptFileError("File is empty (0 bytes)")
    if head.startswith(b"%PDF-") or (b"%PDF-" in head[:1024]):
        return "pdf", "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image", "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image", "jpg"
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return "image", "tiff"
    if head.startswith(b"PK\x03\x04"):
        # zip container; xlsx has xl/ entries. We trust a zip only if extension says xlsx.
        if ext in (".xlsx", ".xlsm"):
            return "xlsx", "xlsx"
        raise UnsupportedFileError("ZIP container that is not an .xlsx workbook")
    if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return "xls", "xls"
    if ext == ".csv" or ext == ".txt":
        sample = head[:4096]
        if b"\x00" in sample:
            raise CorruptFileError("CSV contains binary data")
        return "csv", "csv"
    # Extension claims a known type but magic bytes disagree -> corrupt / mislabeled
    if ext in ALLOWED_EXTENSIONS:
        raise CorruptFileError(f"Content does not match a valid {ext} file (bad header)")
    raise UnsupportedFileError(f"Unsupported file type: {ext or 'no extension'}")


def detect_file(path: str | Path, filename: str | None = None) -> tuple[str, str]:
    p = Path(path)
    with p.open("rb") as f:
        head = f.read(8192)
    return sniff(head, filename or p.name)
