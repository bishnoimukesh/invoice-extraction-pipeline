"""Saving what a person decided, and exporting finished invoices."""

import csv
import io
import re
from collections.abc import Iterable
from datetime import date
from decimal import Decimal
from uuid import UUID

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from invoicebench.items import LineItem, quantity
from invoicebench.normalize import canonical
from invoicebench.schema import FIELD_KINDS

WAITING = "e.status = 'needs_review' AND NOT EXISTS (SELECT 1 FROM reviews r WHERE r.job_id = j.id)"
ITEM_FIELDS = tuple(LineItem.model_fields)
MAX_LENGTH = 300


class Invalid(Exception):
    def __init__(self, problems: dict[str, str]):
        super().__init__("some values are not valid")
        self.problems = problems


class Conflict(Exception):
    """Someone else reviewed the invoice after this person opened it."""


def clean(values: dict[str, str | None]) -> dict[str, str | None]:
    """Put a person's values in standard form, or say which ones cannot be understood."""
    problems, out = {}, {}
    for name in values.keys() - FIELD_KINDS.keys():
        problems[name] = "Unknown field."
    for name, kind in FIELD_KINDS.items():
        if name not in values:
            problems[name] = "Missing. Send null when it is not on the invoice."
            continue
        raw = (values[name] or "").strip()
        value = canonical(kind, raw)
        if value is None:
            out[name] = None
        elif len(raw) > MAX_LENGTH:
            problems[name] = f"Use at most {MAX_LENGTH} characters."
        elif kind == "money" and not isinstance(value, Decimal):
            problems[name] = "Enter an amount, such as 1234.50."
        elif kind == "date" and not isinstance(value, date):
            problems[name] = "Enter a date as YYYY-MM-DD."
        elif kind == "currency" and not re.fullmatch(r"[A-Z]{3}", value):
            problems[name] = "Enter a three-letter code, such as EUR."
        else:
            out[name] = raw if kind in ("text", "id") else str(value)
    if problems:
        raise Invalid(problems)
    return out


def changed_fields(machine: dict, values: dict) -> list[str]:
    return [
        name for name, kind in FIELD_KINDS.items()
        if canonical(kind, machine.get(name, {}).get("value")) != canonical(kind, values[name])
    ]


def clean_items(rows: list[dict]) -> list[dict]:
    """The same for line items. Empty rows are dropped. Problems are named like items.0.amount."""
    problems, out = {}, []
    for n, row in enumerate(rows):
        raw = {name: (row.get(name) or "").strip() or None for name in ITEM_FIELDS}
        if not any(raw.values()):
            continue
        item = dict(raw)
        if raw["description"] is None:
            problems[f"items.{n}.description"] = "Enter a description."
        elif len(raw["description"]) > MAX_LENGTH:
            problems[f"items.{n}.description"] = f"Use at most {MAX_LENGTH} characters."
        if raw["quantity"]:
            item["quantity"] = quantity(raw["quantity"])
            if item["quantity"] is None:
                problems[f"items.{n}.quantity"] = "Enter a number, such as 2."
        for name in ("unit_price", "amount"):
            value = canonical("money", raw[name])
            if value is None:
                continue
            item[name] = str(value)
            if not isinstance(value, Decimal):
                problems[f"items.{n}.{name}"] = "Enter an amount, such as 1234.50."
        out.append(item)
    if problems:
        raise Invalid(problems)
    return out


def machine_items(table: dict | None) -> list[dict] | None:
    """The rows as the machine read them, without their places on the page."""
    return table and [{name: row[name] for name in ITEM_FIELDS} for row in table["rows"]]


def save(
    conn: Connection, document_id: UUID, values: dict, last_review: int | None,
    seconds: float | None, items: list[dict] | None = None,
) -> int | None:
    """Return the review id, or None when there is no result to review."""
    problems = {}
    try:
        values = clean(values)
    except Invalid as e:
        problems = e.problems
    try:
        items = None if items is None else clean_items(items)
    except Invalid as e:
        problems |= e.problems
    if problems:
        raise Invalid(problems)
    with conn.transaction():
        row = conn.execute(
            "SELECT j.id, e.fields, e.items FROM jobs j JOIN extractions e ON e.job_id = j.id "
            "WHERE j.document_id = %s FOR UPDATE OF j",
            (document_id,),
        ).fetchone()
        if row is None:
            return None
        job_id, machine, table = row
        newest = conn.execute(
            "SELECT max(id) FROM reviews WHERE job_id = %s", (job_id,)
        ).fetchone()[0]
        if newest != last_review:
            raise Conflict
        if table is not None and items is None:
            raise Invalid({"items": "Missing. Send an empty list when there are no line items."})
        changed = changed_fields(machine, values)
        if items != machine_items(table):
            changed.append("items")
        return conn.execute(
            "INSERT INTO reviews (job_id, fields, items, changed, seconds) "
            "VALUES (%s, %s, %s, %s, %s) RETURNING id",
            (job_id, Jsonb(values), None if items is None else Jsonb(items), changed, seconds),
        ).fetchone()[0]


def waiting(conn: Connection) -> list[UUID]:
    """Oldest first."""
    rows = conn.execute(
        "SELECT j.document_id FROM jobs j JOIN extractions e ON e.job_id = j.id "
        f"WHERE {WAITING} ORDER BY e.created_at, j.id LIMIT 500"
    ).fetchall()
    return [document_id for (document_id,) in rows]


def finished(conn: Connection) -> list[dict]:
    """Invoices that were approved or reviewed, with their final values."""
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            "SELECT d.id, d.filename, e.fields AS machine, r.fields AS person, "
            "e.items AS machine_items, r.items AS person_items FROM documents d "
            "JOIN jobs j ON j.document_id = d.id JOIN extractions e ON e.job_id = j.id "
            "LEFT JOIN LATERAL (SELECT fields, items FROM reviews WHERE job_id = j.id "
            "ORDER BY id DESC LIMIT 1) r ON true "
            "WHERE e.status = 'approved' OR r.fields IS NOT NULL ORDER BY d.created_at, d.id"
        ).fetchall()
    return [
        {
            "id": str(row["id"]), "file": row["filename"],
            "checked_by": "person" if row["person"] else "confidence score",
            **{
                name: row["person"][name] if row["person"]
                else row["machine"].get(name, {}).get("value")
                for name in FIELD_KINDS
            },
            "items": row["person_items"] if row["person"] else machine_items(row["machine_items"]),
        }
        for row in rows
    ]


def _safe_cell(value: str | None) -> str:
    """Stop spreadsheets from running text taken from an invoice as a formula."""
    text = value or ""
    risky = text.startswith(("=", "+", "-", "@", "\t", "\r"))
    return f"'{text}" if risky and not re.fullmatch(r"-\d+(\.\d+)?", text) else text


def to_csv(rows: Iterable[dict]) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    names = ["id", "file", "checked_by", *FIELD_KINDS]
    writer.writerow(names)
    for row in rows:
        writer.writerow([_safe_cell(row[name]) for name in names])
    return out.getvalue()


def items_to_csv(rows: Iterable[dict]) -> str:
    """One line for each line item, with the id of its invoice."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["id", "file", *ITEM_FIELDS])
    for row in rows:
        for item in row["items"] or []:
            cells = [row["id"], row["file"], *(item[name] for name in ITEM_FIELDS)]
            writer.writerow([_safe_cell(cell) for cell in cells])
    return out.getvalue()


def statistics(conn: Connection) -> dict:
    """How much work the machine saved, and how long people took."""
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(
            "SELECT count(*) AS read, "
            "count(*) FILTER (WHERE e.status = 'approved') AS approved, "
            f"count(*) FILTER (WHERE {WAITING}) AS waiting, "
            "(SELECT count(DISTINCT job_id) FROM reviews) AS reviewed, "
            "(SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY seconds) FROM reviews) "
            "AS median_review_seconds "
            "FROM jobs j JOIN extractions e ON e.job_id = j.id"
        ).fetchone()
