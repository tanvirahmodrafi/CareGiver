from dataclasses import dataclass, field


class IngestError(Exception):
    """Base error for a file that cannot be read."""


class UnsupportedFileError(IngestError):
    pass


class CorruptFileError(IngestError):
    pass


@dataclass
class PageResult:
    page_no: int                    # 1-based page number (or sheet index for spreadsheets)
    text: str = ""
    ocr_used: bool = False
    ocr_confidence: float | None = None   # mean Tesseract word confidence 0-100
    label: str | None = None              # sheet name
    tables: list[dict] | None = None      # spreadsheet rows as dicts
    error: str | None = None              # per-page failure (document continues)
    meta: dict = field(default_factory=dict)
