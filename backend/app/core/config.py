"""Application settings, loaded from environment variables / .env."""
from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # .env is read from the working directory, or from the repo root when running inside backend/.
    # Real environment variables always win over the file.
    model_config = SettingsConfigDict(env_file=("../.env", ".env"), env_file_encoding="utf-8", extra="ignore")

    database_url: str = "postgresql+psycopg://docintel:docintel@localhost:5432/docintel"
    redis_url: str = "redis://localhost:6379/0"
    storage_dir: Path = Path("./storage")

    # Security
    api_key: str = "dev-api-key-change-me"
    cors_origins: str = "http://localhost:3000"
    max_upload_mb: int = 200
    max_files_per_request: int = 50
    rate_limit: str = "120/minute"

    # LLM extraction through OpenRouter (OpenAI-compatible API in front of many model providers)
    openrouter_api_key: str | None = None
    openrouter_model: str = "anthropic/claude-sonnet-5.6"
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_app_name: str | None = "DocIntel"   # optional attribution headers shown in the OpenRouter dashboard
    openrouter_site_url: str | None = None
    llm_max_tokens: int = 16000
    llm_timeout_s: float = 180.0
    llm_max_concurrency: int = 4
    # Not sent unless set: newer models (e.g. Claude Sonnet 5.6) reject sampling parameters, and with
    # require_parameters OpenRouter would then find no endpoint at all ("404 No endpoints found").
    llm_temperature: float | None = None
    extractor: str = "auto"  # auto (LLM if a key is set, else rules) | llm | rules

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

    @field_validator("extractor")
    @classmethod
    def _extractor(cls, v: str) -> str:
        v = (v or "auto").strip().lower()
        v = {"claude": "llm", "openrouter": "llm"}.get(v, v)   # accept older / descriptive names
        if v not in ("auto", "llm", "rules"):
            raise ValueError("EXTRACTOR must be auto, llm or rules")
        return v

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.storage_dir.mkdir(parents=True, exist_ok=True)
    return s
