"""Ingestion facade: one entry point per file kind."""
from app.ingest.detect import detect_file, sniff  # noqa: F401
from app.ingest.types import CorruptFileError, IngestError, PageResult, UnsupportedFileError  # noqa: F401


def read_all(path: str, kind: str) -> list[PageResult]:
    """Read a whole file synchronously (used for small files and tests)."""
    if kind == "pdf":
        from app.ingest.pdf import read_pages
        return read_pages(path)
    if kind == "image":
        from app.ingest.image import read_image
        return read_image(path)
    if kind in ("xlsx", "xls"):
        from app.ingest.spreadsheet import read_excel
        return read_excel(path, kind)
    if kind == "csv":
        from app.ingest.spreadsheet import read_csv
        return read_csv(path)
    raise UnsupportedFileError(kind)
