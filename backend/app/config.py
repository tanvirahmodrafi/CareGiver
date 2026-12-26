"""Application settings, loaded from environment variables / .env."""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "postgresql+psycopg://docintel:docintel@localhost:5432/docintel"
    redis_url: str = "redis://localhost:6379/0"
    storage_dir: Path = Path("./storage")

    # Security
    api_key: str = "dev-api-key-change-me"
    cors_origins: str = "http://localhost:3000"
    max_upload_mb: int = 200
    max_files_per_request: int = 50
    rate_limit: str = "120/minute"

    # Claude
    anthropic_api_key: str | None = None
    claude_model: str = "claude-opus-5-5"
    claude_effort: str = "medium"
    claude_max_concurrency: int = 4
    extractor: str = "auto"  # auto | claude | rules

    # Processing
    pdf_text_min_chars: int = 25        # below this a PDF page is treated as scanned -> OCR
    ocr_dpi: int = 300
    ocr_lang: str = "eng"
    page_batch_size: int = 50           # pages per Celery sub-task for large PDFs
    max_chars_per_extraction: int = 60_000
    amount_tolerance: float = 0.02      # absolute currency-unit tolerance for arithmetic checks
    low_confidence_threshold: float = 0.6

    # Embeddings
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dim: int = 384
    embeddings_enabled: bool = True
    embedding_backend: str = "fastembed"  # fastembed | hash (hash = dependency-free lexical vectors, used in tests)

    celery_eager: bool = False

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.storage_dir.mkdir(parents=True, exist_ok=True)
    return s
