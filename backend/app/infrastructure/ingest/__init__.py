"""Ingestion facade: one entry point per file kind."""
from app.domain.pages import CorruptFileError, IngestError, PageResult, UnsupportedFileError  # noqa: F401
from app.infrastructure.ingest.detect import detect_file, sniff  # noqa: F401


def read_all(path: str, kind: str) -> list[PageResult]:
    """Read a whole file synchronously (used for small files and tests)."""
    if kind == "pdf":
        from app.infrastructure.ingest.pdf import read_pages
        return read_pages(path)
    if kind == "image":
        from app.infrastructure.ingest.image import read_image
        return read_image(path)
    if kind in ("xlsx", "xls"):
        from app.infrastructure.ingest.spreadsheet import read_excel
        return read_excel(path, kind)
    if kind == "csv":
        from app.infrastructure.ingest.spreadsheet import read_csv
        return read_csv(path)
    raise UnsupportedFileError(kind)
