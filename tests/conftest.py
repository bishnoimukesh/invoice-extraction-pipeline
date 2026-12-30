import os

import psycopg
import pytest

from invoiceflow import queue
from invoiceflow.storage import LocalStorage

URL = os.environ.get("TEST_DATABASE_URL")


@pytest.fixture
def url():
    """An empty test database. Its tables are dropped, so never point this at real data."""
    if not URL:
        if os.environ.get("REQUIRE_DATABASE"):
            pytest.fail("TEST_DATABASE_URL is not set")
        pytest.skip("set TEST_DATABASE_URL to run the database tests")
    with psycopg.connect(URL, autocommit=True) as conn:
        if not conn.info.dbname.endswith("_test"):
            pytest.fail("the test database name must end in _test")
        conn.execute("DROP TABLE IF EXISTS reviews, extractions, attempts, jobs, documents")
        queue.migrate(conn)
    return URL


@pytest.fixture
def conn(url):
    with psycopg.connect(url, autocommit=True) as conn:
        yield conn


@pytest.fixture
def storage(tmp_path):
    return LocalStorage(tmp_path / "files")


@pytest.fixture
def add(conn, storage):
    def add(count):
        for i in range(count):
            data = b"%PDF-" + str(i).encode()
            queue.submit(conn, storage.save(data, ".pdf"), f"{i}.pdf", ".pdf", len(data))
    return add
