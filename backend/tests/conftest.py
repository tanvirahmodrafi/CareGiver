"""Test fixtures.

Unit tests need nothing external. API/pipeline tests need PostgreSQL with pgvector; they use
TEST_DATABASE_URL (default: local socket DB `docintel_test`) and are skipped if it is unreachable.
Celery runs eagerly (in-process) and embeddings use the dependency-free hash backend.
"""
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "eval"))
sys.path.insert(0, str(ROOT / "backend"))

os.environ.setdefault("DATABASE_URL", os.environ.get("TEST_DATABASE_URL", "postgresql+psycopg:///docintel_test?host=/tmp"))
os.environ["CELERY_EAGER"] = "true"
os.environ["EMBEDDING_BACKEND"] = "hash"
os.environ["EXTRACTOR"] = "rules"
os.environ["API_KEY"] = "test-key"
os.environ.setdefault("STORAGE_DIR", str(Path(__file__).parent / ".storage"))
os.environ["OPENROUTER_API_KEY"] = ""   # never call the real LLM from tests, even if .env holds a key

import synth  # noqa: E402


@pytest.fixture(scope="session")
def dataset(tmp_path_factory):
    d = tmp_path_factory.mktemp("ds")
    items = synth.build_dataset(d, seed=3, n_single=10)
    return d, {i.filename: i for i in items}


def _db_ok() -> bool:
    try:
        from sqlalchemy import create_engine, text
        eng = create_engine(os.environ["DATABASE_URL"])
        with eng.connect() as c:
            c.execute(text("select 1"))
        eng.dispose()
        return True
    except Exception:
        return False


@pytest.fixture(scope="session")
def db_available():
    if not _db_ok():
        pytest.skip("PostgreSQL test database not reachable (set TEST_DATABASE_URL)")
    return True


@pytest.fixture()
def client(db_available):
    from fastapi.testclient import TestClient
    from sqlalchemy import text

    from app.infrastructure.db.session import get_engine, init_db
    from app.main import app

    init_db()
    with get_engine().begin() as c:
        c.execute(text("TRUNCATE documents, cross_checks RESTART IDENTITY CASCADE"))
    with TestClient(app) as tc:
        tc.headers.update({"X-API-Key": "test-key"})
        yield tc


def upload(client, *paths):
    files = [("files", (Path(p).name, Path(p).read_bytes())) for p in paths]
    r = client.post("/api/documents", files=files)
    assert r.status_code == 202, r.text
    return r.json()
