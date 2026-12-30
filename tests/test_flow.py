import subprocess
import sys
import threading
import time
from pathlib import Path

import anthropic
import httpx2
import psycopg
import pytest
from fastapi.testclient import TestClient

from invoicebench.confidence import ConfidenceModel
from invoicebench.extract import Extraction
from invoicebench.generate import generate
from invoicebench.schema import FIELD_KINDS
from invoiceflow import queue
from invoiceflow.api import MAX_BYTES, create_app
from invoiceflow.config import Config
from invoiceflow.judge import Judge, Verdict
from invoiceflow.worker import Worker

VERDICT = Verdict({"total": {"value": "1.00", "quote": "$1.00"}}, "needs_review", "test")
GOOD = Extraction(values={"total": "1.00"}, quotes={"total": "$1.00"}, cost_usd=0.01)


class Script:
    """An extractor that returns or raises the given results in turn, then repeats the last."""

    name = "script"

    def __init__(self, *results, cost=0.0):
        self.results, self.cost, self.calls = list(results), cost, 0

    def max_cost(self, path):
        return self.cost

    def __call__(self, path):
        self.calls += 1
        result = self.results.pop(0) if len(self.results) > 1 else self.results[0]
        if isinstance(result, Exception):
            raise result
        return result


def quick_judge(path, first, second):
    """Skips the page reading, which most of these tests do not need."""
    return VERDICT


def worker(url, storage, extractor, **options):
    return Worker(url, storage, extractor, options.pop("judge", quick_judge), **options)


def one(conn, sql, *args):
    return conn.execute(sql, args).fetchone()[0]


def drain(busy, conn, limit=50):
    for _ in range(limit):
        if not busy.step(conn):
            if not one(conn, "SELECT count(*) FROM jobs WHERE state = 'queued' "
                             "AND run_after < now() + interval '5 seconds'"):
                return
            time.sleep(0.01)


def test_killing_workers_loses_and_duplicates_nothing(conn, url, storage, add):
    add(24)
    # Allow many attempts: this test is about crashes, not about giving up.
    conn.execute("UPDATE jobs SET max_attempts = 1000")
    script = Path(__file__).with_name("slow_worker.py")

    def start():
        return subprocess.Popen([sys.executable, str(script), url, str(storage.root)])

    workers = [start() for _ in range(3)]
    try:
        kills, deadline = 0, time.monotonic() + 60
        while kills < 5:
            assert time.monotonic() < deadline
            # Kill only while jobs are held, so that work really is interrupted.
            if one(conn, "SELECT count(*) FROM jobs WHERE state = 'running'") >= 3:
                workers[kills % 3].kill()
                workers[kills % 3].wait()
                workers[kills % 3] = start()
                kills += 1
            time.sleep(0.1)
        while one(conn, "SELECT count(*) FROM jobs WHERE state <> 'done'"):
            assert time.monotonic() < deadline
            time.sleep(0.05)
    finally:
        for w in workers:
            w.kill()
            w.wait()
    assert one(conn, "SELECT count(*) FROM attempts WHERE outcome = 'lost'") >= 1
    assert one(conn, "SELECT count(*) FROM attempts WHERE outcome = 'succeeded'") == 24
    values = conn.execute("SELECT fields->'total'->>'value' FROM extractions").fetchall()
    assert sorted(v for (v,) in values) == sorted(f"%PDF-{i}" for i in range(24))


def test_a_worker_that_lost_its_lease_cannot_save(conn, add):
    add(1)
    old = queue.claim(conn, "m", lease_seconds=0)
    new = queue.claim(conn, "m", lease_seconds=60)
    assert new.id == old.id and new.token != old.token
    assert not queue.renew(conn, old, 60)
    assert not queue.finish(conn, old, "m", GOOD, VERDICT)
    queue.fail(conn, old, Extraction(values=None, error="late"), None)
    assert one(conn, "SELECT state FROM jobs") == "running"
    assert queue.finish(conn, new, "m", GOOD, VERDICT)
    assert one(conn, "SELECT count(*) FROM extractions") == 1
    # Both calls were paid for, so both are counted.
    assert one(conn, "SELECT count(*) FROM attempts WHERE outcome = 'lost'") == 1


def test_the_lease_is_renewed_during_slow_work(conn, url, storage, add):
    add(1)

    class Slow(Script):
        def __call__(self, path):
            time.sleep(0.9)
            with psycopg.connect(url, autocommit=True) as other:
                assert queue.claim(other, "thief", 60) is None
            return super().__call__(path)

    assert worker(url, storage, Slow(GOOD), lease_seconds=0.3).step(conn)
    assert one(conn, "SELECT state FROM jobs") == "done"


def test_a_document_that_kills_every_worker_is_given_up(conn, add):
    add(1)
    for _ in range(4):
        assert queue.claim(conn, "m", lease_seconds=0)
    assert queue.claim(conn, "m", lease_seconds=0) is None
    assert one(conn, "SELECT state FROM jobs") == "failed"
    assert one(conn, "SELECT count(*) FROM attempts WHERE outcome = 'lost'") == 4


def test_retries_then_succeeds_and_counts_every_cost(conn, url, storage, add):
    add(1)
    request = httpx2.Request("POST", "http://x")
    extractor = Script(
        anthropic.APIConnectionError(request=request),
        Extraction(values=None, error="bad json", retryable=True, cost_usd=0.02), GOOD,
        cost=0.05,
    )
    drain(worker(url, storage, extractor, retry_base=0.001), conn)
    assert one(conn, "SELECT state FROM jobs") == "done"
    assert one(conn, "SELECT attempts FROM jobs") == 3
    assert one(conn, "SELECT sum(cost_usd) FROM attempts") == pytest.approx(0.08)


@pytest.mark.parametrize("error,calls", [
    (ValueError("unreadable"), 1), (Extraction(values=None, error="x", retryable=True), 4),
    (RuntimeError("bug"), 4),
])
def test_gives_up_at_the_right_time(conn, url, storage, add, error, calls):
    add(1)
    extractor = Script(error)
    drain(worker(url, storage, extractor, retry_base=0.001), conn)
    assert extractor.calls == calls
    assert one(conn, "SELECT state FROM jobs") == "failed"


def test_a_bad_key_stops_the_worker_without_failing_the_invoice(conn, url, storage, add):
    add(1)
    response = httpx2.Response(401, request=httpx2.Request("POST", "http://x"))
    error = anthropic.AuthenticationError("no", response=response, body=None)
    with pytest.raises(anthropic.AuthenticationError):
        worker(url, storage, Script(error)).step(conn)
    assert one(conn, "SELECT state FROM jobs") == "queued"
    assert one(conn, "SELECT attempts FROM jobs") == 0


def test_parallel_workers_stay_within_the_daily_limit(conn, url, storage, add):
    add(10)
    extractor = Script(Extraction(values={"total": "1"}, cost_usd=0.1), cost=0.1)

    def work():
        with psycopg.connect(url, autocommit=True) as own:
            while worker(url, storage, extractor, daily_limit=0.35).step(own):
                pass

    threads = [threading.Thread(target=work) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert extractor.calls == 3
    assert one(conn, "SELECT count(*) FROM jobs WHERE state = 'queued' AND attempts = 0") == 7


@pytest.fixture
def client(url, tmp_path):
    with TestClient(create_app(Config(database_url=url, storage=tmp_path / "files"))) as client:
        yield client


def test_upload_to_result(client, conn, url, storage, tmp_path):
    generate(tmp_path / "gen", 1)
    pdf = (tmp_path / "gen" / "gen-00000.pdf").read_bytes()
    first = client.post("/documents", files={"file": ("a.pdf", pdf)})
    again = client.post("/documents", files={"file": ("b.pdf", pdf)})
    assert (first.status_code, again.status_code) == (202, 200)
    assert first.json()["id"] == again.json()["id"]
    drain(worker(url, storage, Script(GOOD)), conn)
    detail = client.get(f"/documents/{first.json()['id']}").json()
    assert detail["state"] == "done" and detail["history"][0]["outcome"] == "succeeded"
    assert detail["extraction"]["fields"]["total"] == VERDICT.fields["total"]
    assert len(client.get("/documents").json()) == 1


def trusting(threshold):
    """A model that trusts exactly the fields the second read agrees with."""
    return ConfidenceModel(
        {"second_read_agrees": 10.0}, -5.0, threshold, extractor="script", second="script"
    )


@pytest.mark.parametrize("model,second,audit,status,reason", [
    (trusting(0.9), "120.00", 0.0, "approved", "above the threshold"),
    (trusting(0.9), "125.00", 0.0, "needs_review", "doubtful: total"),
    (trusting(0.9), "120.00", 1.0, "needs_review", "random check"),
    (trusting(None), "120.00", 0.0, "needs_review", "doubtful"),
    (ConfidenceModel({}, 9.0, 0.5, extractor="other"), "120.00", 0.0, "needs_review", "no conf"),
    (None, "120.00", 0.0, "needs_review", "no confidence score"),
])
def test_only_trusted_invoices_skip_review(
    conn, url, storage, tmp_path, model, second, audit, status, reason
):
    generate(tmp_path / "gen", 1)
    pdf = (tmp_path / "gen" / "gen-00000.pdf").read_bytes()
    queue.submit(conn, storage.save(pdf, ".pdf"), "a.pdf", ".pdf", len(pdf))
    empty = dict.fromkeys(FIELD_KINDS)
    readers = [Script(Extraction(values={**empty, "total": t}, cost_usd=0.01))
               for t in ("120.00", second)]
    judge = Judge(model, "script", "script", audit_share=audit)
    drain(worker(url, storage, readers[0], judge=judge, second=readers[1]), conn)
    saved = conn.execute("SELECT status, reason FROM extractions").fetchone()
    assert saved[0] == status and reason in saved[1]
    assert one(conn, "SELECT sum(cost_usd) FROM attempts") == pytest.approx(0.02)


@pytest.mark.parametrize("amounts,error,reason", [
    (["100.00", "20"], None, "above the threshold"),
    (["100.00"], None, "doubtful: line items"),
    (None, "stopped: length", "doubtful: line items"),
])
def test_line_items_are_trusted_only_when_they_add_up(
    conn, url, storage, tmp_path, amounts, error, reason
):
    generate(tmp_path / "gen", 1)
    pdf = (tmp_path / "gen" / "gen-00000.pdf").read_bytes()
    queue.submit(conn, storage.save(pdf, ".pdf"), "a.pdf", ".pdf", len(pdf))
    values = {**dict.fromkeys(FIELD_KINDS), "total": "120.00"}
    first, second = (Script(Extraction(values=values)) for _ in range(2))
    rows = amounts and [
        {"description": "Tea", "quantity": None, "unit_price": None, "amount": a} for a in amounts
    ]
    first.items = lambda path: (rows, error, 1.0)
    judge = Judge(trusting(0.9), "script", "script", audit_share=0)
    drain(worker(url, storage, first, judge=judge, second=second, line_items=True), conn)
    saved = conn.execute("SELECT reason, items FROM extractions").fetchone()
    assert reason in saved[0] and saved[1]["error"] == error
    assert len(saved[1]["rows"]) == len(amounts or [])


def test_bad_uploads_are_refused(client, conn):
    assert client.post("/documents", files={"file": ("a.pdf", b"<html>")}).status_code == 415
    big = b"%PDF-" + bytes(MAX_BYTES)
    assert client.post("/documents", files={"file": ("a.pdf", big)}).status_code == 413
    assert one(conn, "SELECT count(*) FROM documents") == 0


def test_only_failed_documents_can_be_retried(client, conn, url, storage):
    doc = client.post("/documents", files={"file": ("a.pdf", b"%PDF-1")}).json()["id"]
    assert client.post(f"/documents/{doc}/retry").status_code == 409
    drain(worker(url, storage, Script(ValueError("unreadable"))), conn)
    assert client.post(f"/documents/{doc}/retry").status_code == 202
    drain(worker(url, storage, Script(GOOD)), conn)
    assert client.get(f"/documents/{doc}").json()["state"] == "done"
