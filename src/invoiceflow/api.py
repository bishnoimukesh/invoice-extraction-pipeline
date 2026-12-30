from contextlib import asynccontextmanager
from importlib.resources import files
from typing import Annotated
from uuid import UUID

from fastapi import FastAPI, HTTPException, Query, Response, UploadFile
from fastapi.responses import HTMLResponse
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from invoicebench.schema import FIELD_KINDS

from . import queue
from .config import Config
from .storage import LocalStorage, detect

MAX_BYTES = 20 * 1024 * 1024
SUMMARY = (
    "SELECT d.id, d.filename, d.size_bytes, d.created_at, j.state, j.attempts, "
    "j.last_error, e.status AS review, e.reason FROM documents d "
    "JOIN jobs j ON j.document_id = d.id LEFT JOIN extractions e ON e.job_id = j.id "
)


def create_app(config: Config | None = None) -> FastAPI:
    config = config or Config()
    storage = LocalStorage(config.storage)
    pool = ConnectionPool(config.database_url, open=False, kwargs={"autocommit": True})

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        pool.open(wait=True)
        with pool.connection() as conn:
            queue.migrate(conn)
        yield
        pool.close()

    app = FastAPI(title="Invoice pipeline", lifespan=lifespan)

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def page() -> HTMLResponse:
        html = files("invoiceflow").joinpath("page.html").read_text(encoding="utf-8")
        return HTMLResponse(html, headers={
            "Content-Security-Policy":
                "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                "connect-src 'self'; frame-ancestors 'none'",
        })

    @app.get("/health")
    def health() -> dict:
        with pool.connection(timeout=5) as conn:
            conn.execute("SELECT 1")
        return {"status": "ok"}

    @app.post("/documents", status_code=202)
    def upload(file: UploadFile, response: Response) -> dict:
        data = file.file.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise HTTPException(413, "The file is larger than 20 MB.")
        suffix = detect(data)
        if suffix is None:
            raise HTTPException(415, "Upload a PDF, PNG or JPEG file.")
        sha256 = storage.save(data, suffix)  # Before the job, so a worker always finds the file.
        name = (file.filename or "invoice").replace("\x00", "")[:255]
        with pool.connection() as conn:
            document_id, created = queue.submit(conn, sha256, name, suffix, len(data))
        if not created:
            response.status_code = 200
        return {"id": document_id, "created": created}

    @app.get("/documents")
    def recent(limit: Annotated[int, Query(ge=1, le=200)] = 50) -> list[dict]:
        with pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            return cur.execute(SUMMARY + "ORDER BY d.created_at DESC LIMIT %s", (limit,)).fetchall()

    @app.get("/documents/{document_id}")
    def detail(document_id: UUID) -> dict:
        with pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            row = cur.execute(SUMMARY + "WHERE d.id = %s", (document_id,)).fetchone()
            if row is None:
                raise HTTPException(404, "No such document.")
            row["extraction"] = cur.execute(
                "SELECT e.method, e.fields, e.created_at FROM extractions e "
                "JOIN jobs j ON j.id = e.job_id WHERE j.document_id = %s", (document_id,)
            ).fetchone()
            if row["extraction"]:  # Postgres does not keep key order; show the usual order.
                fields = row["extraction"]["fields"]
                row["extraction"]["fields"] = {k: fields[k] for k in FIELD_KINDS if k in fields}
            row["history"] = cur.execute(
                "SELECT a.method, a.outcome, a.error, a.cost_usd, a.started_at, a.finished_at "
                "FROM attempts a JOIN jobs j ON j.id = a.job_id WHERE j.document_id = %s "
                "ORDER BY a.started_at", (document_id,)
            ).fetchall()
        return row

    @app.post("/documents/{document_id}/retry", status_code=202)
    def retry(document_id: UUID) -> dict:
        with pool.connection() as conn:
            if not queue.retry(conn, document_id):
                raise HTTPException(409, "Only a failed document can be retried.")
        return {"id": document_id}

    return app
