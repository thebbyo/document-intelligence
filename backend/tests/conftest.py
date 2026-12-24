import os
import tempfile
from pathlib import Path

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())
os.environ.setdefault("RATE_LIMIT_PER_MINUTE", "100000")

import pytest  # noqa: E402

from app import jobs, pipeline  # noqa: E402
from app.config import settings  # noqa: E402
from app.db import migrate, pool, tx  # noqa: E402

TEST_SCHEMA = "docintel_tests"


@pytest.fixture(scope="session")
def schema():
    """Tests live in a schema of their own, so real documents in the same database are never touched."""
    with tx() as conn:
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        conn.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
        conn.execute(f"CREATE SCHEMA IF NOT EXISTS {TEST_SCHEMA}")
        conn.execute(f"ALTER ROLE CURRENT_USER IN DATABASE {conn.info.dbname} SET search_path = {TEST_SCHEMA}, public")
    pool().close()
    from app.db import close_pool

    close_pool()
    migrate()
    yield
    with tx() as conn:
        conn.execute(f"ALTER ROLE CURRENT_USER IN DATABASE {conn.info.dbname} RESET search_path")


@pytest.fixture
def db(schema):
    """Each test starts with no documents. Everything else hangs off documents and goes with them."""
    with tx() as conn:
        assert conn.execute("SELECT current_schema() AS s").fetchone()["s"] == TEST_SCHEMA
        conn.execute(f"DELETE FROM {TEST_SCHEMA}.reconciliations")
        conn.execute(f"DELETE FROM {TEST_SCHEMA}.documents")
    return tx


@pytest.fixture
def client(db):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture
def config(monkeypatch):
    def set_(**values):
        for k, v in values.items():
            monkeypatch.setattr(settings(), k, v)

    return set_


@pytest.fixture
def drain(db):
    """Runs queued jobs here, in order, ignoring retry waits."""

    def run(limit=500):
        for _ in range(limit):
            with tx() as conn:
                conn.execute("UPDATE jobs SET run_after = now() WHERE status = 'queued'")
                job = jobs.claim(conn, "test")
            if job is None:
                return
            pipeline.run(job)
        raise AssertionError("jobs did not finish")

    return run


@pytest.fixture
def send(client, drain):
    """Uploads {name: bytes}, processes them and returns {name: document}."""

    def go(files: dict[str, bytes], process=True):
        res = client.post("/api/documents", files=[("files", (n, b)) for n, b in files.items()])
        assert res.status_code == 202, res.text
        results = {r["filename"]: r for r in res.json()["results"]}
        if process:
            drain()
        return {n: client.get(f"/api/documents/{r['id']}").json() if "id" in r else r for n, r in results.items()}

    return go


@pytest.fixture
def records(client):
    def get(doc):
        rows = client.get("/api/records", params={"document_id": doc["id"], "limit": 500}).json()["records"]
        return [client.get(f"/api/records/{r['id']}").json() for r in rows]

    return get


@pytest.fixture
def on_disk(tmp_path):
    def write(data: bytes, name="file") -> Path:
        p = tmp_path / name
        p.write_bytes(data)
        return p

    return write
