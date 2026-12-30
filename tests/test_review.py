import csv
import io

import psycopg
import pytest
from fastapi.testclient import TestClient

from invoicebench import dataset
from invoicebench.extract import Extraction, RulesExtractor
from invoicebench.generate import generate
from invoicebench.schema import FIELD_KINDS
from invoiceflow import labels, queue, review
from invoiceflow.api import create_app
from invoiceflow.config import Config
from invoiceflow.judge import Verdict
from invoiceflow.worker import Worker

MACHINE = {
    "invoice_number": "A-1", "issue_date": "2024-03-05", "due_date": None,
    "vendor_name": "=HYPERLINK(1)", "buyer_name": "Orchard", "currency": "EUR",
    "subtotal": "100.00", "tax": "20.00", "total": "125.00",
}
RIGHT = {**MACHINE, "total": "1.120,00 €", "due_date": "25/03/2024"}


@pytest.fixture
def client(url, storage):
    with TestClient(create_app(Config(database_url=url, storage=storage.root))) as client:
        yield client


@pytest.fixture
def finished(conn, client, tmp_path):
    """Upload an invoice and save a machine result for it."""
    generate(tmp_path / "gen", 3)

    def make(i, status="needs_review", items=None):
        pdf = (tmp_path / "gen" / f"gen-{i:05d}.pdf").read_bytes()
        document = client.post("/documents", files={"file": (f"{i}.pdf", pdf)}).json()["id"]
        fields = {name: {"value": value} for name, value in MACHINE.items()}
        job = queue.claim(conn, "m", 60)
        result = Extraction(values=MACHINE)
        assert queue.finish(conn, job, "m", result, Verdict(fields, status, "test", items))
        return document

    return make


def send(client, document, values=RIGHT, last_review=None, **more):
    body = {"values": values, "last_review": last_review, "seconds": 12.5, **more}
    return client.post(f"/documents/{document}/review", json=body)


def test_a_review_is_saved_beside_the_machine_result(client, finished):
    first, second = finished(0), finished(1)
    assert client.get("/reviews/waiting").json() == [first, second]
    assert send(client, first).status_code == 201
    assert client.get("/reviews/waiting").json() == [second]
    detail = client.get(f"/documents/{first}").json()
    assert detail["last_review"]["fields"]["total"] == "1120.00"
    assert detail["last_review"]["fields"]["due_date"] == "2024-03-25"
    assert detail["last_review"]["changed"] == ["due_date", "total"]
    assert detail["extraction"]["fields"]["total"]["value"] == "125.00"
    stats = client.get("/statistics").json()
    assert stats == {"read": 2, "approved": 0, "waiting": 1, "reviewed": 1,
                     "median_review_seconds": 12.5}


def test_two_people_cannot_overwrite_each_other(client, finished):
    document = finished(0)
    saved = send(client, document).json()["id"]
    assert send(client, document).status_code == 409
    assert send(client, document, last_review=saved).status_code == 201


@pytest.mark.parametrize("field,value", [
    ("total", "about 5"), ("issue_date", "03/04/2024"), ("currency", "euros"),
    ("vendor_name", "x" * 301), ("surprise", "1"),
])
def test_unclear_values_are_refused_with_a_reason(client, finished, field, value):
    reply = send(client, finished(0), {**RIGHT, field: value})
    assert reply.status_code == 422 and list(reply.json()["detail"]["fields"]) == [field]


def test_a_missing_field_is_not_taken_as_empty():
    with pytest.raises(review.Invalid) as e:
        review.clean({})
    assert e.value.problems.keys() == FIELD_KINDS.keys()


def test_export_has_only_finished_invoices_and_no_formulas(client, finished):
    finished(0)
    approved, reviewed = finished(1, "approved"), finished(2)
    send(client, reviewed)
    rows = client.get("/export").json()
    assert [(r["id"], r["checked_by"], r["total"]) for r in rows] == [
        (approved, "confidence score", "125.00"), (reviewed, "person", "1120.00"),
    ]
    table = list(csv.DictReader(io.StringIO(client.get("/export?format=csv").text)))
    assert len(table) == 2 and table[0]["vendor_name"] == "'=HYPERLINK(1)"


def test_reviews_become_labels_but_trusted_values_do_not(conn, client, finished, storage, tmp_path):
    document, untouched = finished(0), finished(1)
    conn.execute("UPDATE extractions SET fields = jsonb_set(fields, '{tax,trusted}', 'true')")
    conn.execute(
        "UPDATE extractions SET fields = jsonb_set(fields, '{total,trusted}', 'true')")
    saved = send(client, document).json()["id"]
    send(client, document, {**RIGHT, "currency": "USD"}, saved)
    counts = labels.export(conn, storage, tmp_path / "out")
    [doc] = dataset.load(tmp_path / "out")
    assert doc.id == document != untouched and doc.path.read_bytes().startswith(b"%PDF")
    assert doc.labels["currency"] == "USD" and doc.labels["total"] == "1120.00"
    assert "tax" not in doc.labels  # Trusted and not changed, so nobody confirmed it.
    assert counts == {"documents": 1, "labels": 8, "corrections": 3}


TEA = {"description": "=Tea", "quantity": "2", "unit_price": "5.00", "amount": "10.00"}
TABLE = {"rows": [{**TEA, "place": None}], "trusted": True, "error": None}


def test_line_items_are_reviewed_and_exported(client, finished):
    approved, document = finished(0, "approved", TABLE), finished(1, items=TABLE)
    assert send(client, document).json()["detail"]["fields"].keys() == {"items"}
    bad = [{"amount": "x"}, {}, {**TEA, "quantity": "some"}]
    assert send(client, document, {**RIGHT, "tax": "x"}, items=bad).json()["detail"][
        "fields"].keys() == {"tax", "items.0.description", "items.0.amount", "items.2.quantity"}
    rice = {"description": "Rice", "quantity": "1 x", "amount": "1.120,00"}
    assert send(client, document, items=[TEA, {}, rice]).status_code == 201
    fixed = {"description": "Rice", "quantity": "1", "unit_price": None, "amount": "1120.00"}
    detail = client.get(f"/documents/{document}").json()
    assert detail["last_review"]["items"] == [TEA, fixed]
    assert detail["last_review"]["changed"] == ["due_date", "total", "items"]
    assert detail["extraction"]["items"] == TABLE
    assert [row["items"] for row in client.get("/export").json()] == [[TEA], [TEA, fixed]]
    table = client.get("/export?format=csv&what=items").text
    rows = list(csv.DictReader(io.StringIO(table)))
    assert [(r["id"], r["description"]) for r in rows] == [
        (approved, "'=Tea"), (document, "'=Tea"), (document, "Rice"),
    ]


def test_only_checked_line_items_become_labels(conn, client, finished, storage, tmp_path):
    trusted, doubtful = finished(0, items=TABLE), finished(1, items={**TABLE, "trusted": False})
    for document in (trusted, doubtful):
        assert send(client, document, items=[TEA]).status_code == 201
    labels.export(conn, storage, tmp_path / "out")
    assert {d.id: d.items for d in dataset.load(tmp_path / "out")} == {
        trusted: None, doubtful: [TEA],
    }


def test_page_images(client, finished):
    document = finished(0)
    image = client.get(f"/documents/{document}/pages/0.png")
    assert image.content.startswith(b"\x89PNG") and image.headers["x-page-count"] == "1"
    assert client.get(f"/documents/{document}/pages/1.png").status_code == 404


@pytest.mark.parametrize("path", ["/", "/review", "/style.css"])
def test_pages_load_and_cannot_be_framed(client, path):
    reply = client.get(path)
    assert reply.status_code == 200
    assert "frame-ancestors 'none'" in reply.headers["content-security-policy"]


def test_a_worker_can_start_before_the_api(url, storage):
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("DROP TABLE reviews, extractions, attempts, jobs, documents CASCADE")
        early = Worker(url, storage, RulesExtractor())
        early.stop.set()
        early.run()
        assert review.statistics(conn)["read"] == 0
