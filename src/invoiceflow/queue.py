"""A job queue in Postgres.

A worker holds a job through a lease that it keeps renewing. If the worker dies, the lease runs
out and another worker takes the job. Each claim has a new token, and only the current token can
finish the job, so a slow worker that lost its lease cannot save a second result.

The model may therefore be called more than once for a document, but one result is saved.
"""

from dataclasses import dataclass
from importlib.resources import files
from uuid import UUID

from psycopg import Connection
from psycopg.types.json import Jsonb

from invoicebench.extract import Extraction

from .judge import Verdict

BUDGET_LOCK = 7_314_001


@dataclass(frozen=True)
class Job:
    id: int
    token: UUID
    attempt: int
    max_attempts: int
    sha256: str
    suffix: str


def migrate(conn: Connection) -> None:
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(7314002)")  # Several services may start at once.
        conn.execute(files("invoiceflow").joinpath("schema.sql").read_text(encoding="utf-8"))


def submit(
    conn: Connection, sha256: str, filename: str, suffix: str, size: int
) -> tuple[UUID, bool]:
    """Save the document and its job together. Return its id and whether it is new."""
    with conn.transaction():
        row = conn.execute(
            "INSERT INTO documents (sha256, filename, suffix, size_bytes) VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (sha256) DO NOTHING RETURNING id",
            (sha256, filename, suffix, size),
        ).fetchone()
        if row:
            conn.execute("INSERT INTO jobs (document_id) VALUES (%s)", row)
            return row[0], True
    row = conn.execute("SELECT id FROM documents WHERE sha256 = %s", (sha256,)).fetchone()
    return row[0], False


def claim(conn: Connection, method: str, lease_seconds: float) -> Job | None:
    with conn.transaction():
        conn.execute(  # A document that keeps killing its worker must not be retried forever.
            "WITH dead AS (UPDATE jobs SET state = 'failed', lease_token = NULL, "
            "last_error = 'the worker stopped during every attempt' WHERE id IN ("
            "SELECT id FROM jobs WHERE state = 'running' AND lease_until < now() "
            "AND attempts >= max_attempts FOR UPDATE SKIP LOCKED) RETURNING id) "
            "UPDATE attempts SET outcome = 'lost', finished_at = now() "
            "FROM dead WHERE job_id = dead.id AND outcome = 'running'"
        )
        row = conn.execute(
            "UPDATE jobs SET state = 'running', attempts = attempts + 1, "
            "lease_token = gen_random_uuid(), lease_until = now() + make_interval(secs => %s) "
            "WHERE id = (SELECT id FROM jobs WHERE run_after <= now() AND (state = 'queued' "
            "OR (state = 'running' AND lease_until < now() AND attempts < max_attempts)) "
            "ORDER BY run_after, id LIMIT 1 FOR UPDATE SKIP LOCKED) "
            "RETURNING id, lease_token, attempts, max_attempts, document_id",
            (lease_seconds,),
        ).fetchone()
        if row is None:
            return None
        job_id, token, attempt, max_attempts, document_id = row
        conn.execute(
            "UPDATE attempts SET outcome = 'lost', finished_at = now() "
            "WHERE job_id = %s AND outcome = 'running'",
            (job_id,),
        )
        conn.execute(
            "INSERT INTO attempts (lease_token, job_id, method) VALUES (%s, %s, %s)",
            (token, job_id, method),
        )
        sha256, suffix = conn.execute(
            "SELECT sha256, suffix FROM documents WHERE id = %s", (document_id,)
        ).fetchone()
    return Job(job_id, token, attempt, max_attempts, sha256, suffix)


def renew(conn: Connection, job: Job, lease_seconds: float) -> bool:
    return conn.execute(
        "UPDATE jobs SET lease_until = now() + make_interval(secs => %s) "
        "WHERE id = %s AND lease_token = %s AND state = 'running'",
        (lease_seconds, job.id, job.token),
    ).rowcount == 1


def reserve(conn: Connection, job: Job, amount: float, daily_limit: float) -> bool:
    """Set aside the highest possible cost. Workers take turns, so together they stay in budget."""
    if amount == 0:
        return True
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (BUDGET_LOCK,))
        spent = conn.execute(
            "SELECT coalesce(sum(cost_usd), 0) FROM attempts "
            "WHERE started_at >= date_trunc('day', now(), 'UTC')"
        ).fetchone()[0]
        if spent + amount > daily_limit:
            return False
        conn.execute(
            "UPDATE attempts SET cost_usd = %s WHERE lease_token = %s", (amount, job.token)
        )
    return True


def _close_attempt(conn: Connection, job: Job, outcome: str, result: Extraction) -> None:
    # The cost is recorded even when the lease was lost, because the money was still spent.
    conn.execute(
        "UPDATE attempts SET outcome = CASE WHEN outcome = 'running' THEN %s ELSE outcome END, "
        "error = %s, cost_usd = %s, input_tokens = %s, output_tokens = %s, finished_at = now() "
        "WHERE lease_token = %s",
        (outcome, result.error, result.cost_usd, result.input_tokens, result.output_tokens,
         job.token),
    )


def finish(
    conn: Connection, job: Job, method: str, result: Extraction, verdict: Verdict
) -> bool:
    """Save the result and close the job in one transaction. False if the lease was lost."""
    with conn.transaction():
        owned = conn.execute(
            "UPDATE jobs SET state = 'done', lease_token = NULL, lease_until = NULL, "
            "last_error = NULL WHERE id = %s AND lease_token = %s AND state = 'running'",
            (job.id, job.token),
        ).rowcount == 1
        _close_attempt(conn, job, "succeeded" if owned else "lost", result)
        if owned:
            conn.execute(
                "INSERT INTO extractions (job_id, method, fields, items, status, reason) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                (job.id, method, Jsonb(verdict.fields),
                 None if verdict.items is None else Jsonb(verdict.items),
                 verdict.status, verdict.reason),
            )
    return owned


def fail(conn: Connection, job: Job, result: Extraction, retry_in: float | None) -> None:
    """Queue the job again after retry_in seconds, or give up when it is None."""
    with conn.transaction():
        conn.execute(
            "UPDATE jobs SET state = CASE WHEN %(wait)s::float8 IS NULL THEN 'failed' "
            "ELSE 'queued' END, run_after = now() + make_interval(secs => coalesce(%(wait)s, 0)), "
            "lease_token = NULL, lease_until = NULL, last_error = %(error)s "
            "WHERE id = %(id)s AND lease_token = %(token)s AND state = 'running'",
            {"wait": retry_in, "error": result.error, "id": job.id, "token": job.token},
        )
        _close_attempt(conn, job, "failed", result)


def put_back(conn: Connection, job: Job, reason: str, wait: float) -> None:
    """Return a job that was never tried, without using up one of its attempts."""
    with conn.transaction():
        conn.execute(
            "UPDATE jobs SET state = 'queued', attempts = attempts - 1, lease_token = NULL, "
            "lease_until = NULL, run_after = now() + make_interval(secs => %s), last_error = %s "
            "WHERE id = %s AND lease_token = %s AND state = 'running'",
            (wait, reason, job.id, job.token),
        )
        _close_attempt(conn, job, "put back", Extraction(values=None, error=reason))


def retry(conn: Connection, document_id: UUID) -> bool:
    """A person asks for another set of attempts at a failed document."""
    return conn.execute(
        "UPDATE jobs SET state = 'queued', max_attempts = attempts + 4, run_after = now() "
        "WHERE document_id = %s AND state = 'failed'",
        (document_id,),
    ).rowcount == 1
