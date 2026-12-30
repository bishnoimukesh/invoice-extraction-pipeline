import io
from contextlib import asynccontextmanager
from importlib.resources import files
from typing import Annotated, Literal
from uuid import UUID

from fastapi import FastAPI, HTTPException, Query, Response, UploadFile
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, ConfigDict, Field

from invoicebench import pages
from invoicebench.schema import FIELD_KINDS

from . import queue, review
from .config import Config
from .storage import LocalStorage, detect

MAX_BYTES = 20 * 1024 * 1024


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str | None = None
    quantity: str | None = None
    unit_price: str | None = None
    amount: str | None = None


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid")

    values: dict[str, str | None]
    items: list[Item] | None = Field(default=None, max_length=1000)
    last_review: int | None = Field(description="The review id seen when the page was opened")
    seconds: float | None = Field(default=None, ge=0, le=86400)


SUMMARY = (
    "SELECT d.id, d.filename, d.size_bytes, d.created_at, j.state, j.attempts, "
    "j.last_error, e.status AS review, e.reason, "
    "EXISTS (SELECT 1 FROM reviews r WHERE r.job_id = j.id) AS reviewed FROM documents d "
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

    def static(name: str, media_type: str) -> Response:
        text = files("invoiceflow").joinpath(name).read_text(encoding="utf-8")
        return Response(text, media_type=media_type, headers={
            "Content-Security-Policy":
                "default-src 'none'; script-src 'unsafe-inline'; "
                "style-src 'self' 'unsafe-inline'; img-src 'self' blob:; connect-src 'self'; "
                "base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
            "X-Content-Type-Options": "nosniff",
        })

    @app.get("/", include_in_schema=False)
    def page() -> Response:
        return static("page.html", "text/html")

    @app.get("/review", include_in_schema=False)
    def review_page() -> Response:
        return static("review.html", "text/html")

    @app.get("/style.css", include_in_schema=False)
    def style() -> Response:
        return static("style.css", "text/css")

    @app.get("/favicon.ico", include_in_schema=False, status_code=204)
    def no_icon() -> None:
        """Browsers always ask; there is none."""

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
                "SELECT e.method, e.fields, e.items, e.created_at FROM extractions e "
                "JOIN jobs j ON j.id = e.job_id WHERE j.document_id = %s", (document_id,)
            ).fetchone()
            if row["extraction"]:  # Postgres does not keep key order; show the usual order.
                fields = row["extraction"]["fields"]
                row["extraction"]["fields"] = {k: fields[k] for k in FIELD_KINDS if k in fields}
            row["last_review"] = cur.execute(
                "SELECT r.id, r.fields, r.items, r.changed, r.created_at FROM reviews r "
                "JOIN jobs j ON j.id = r.job_id WHERE j.document_id = %s "
                "ORDER BY r.id DESC LIMIT 1", (document_id,)
            ).fetchone()
            row["history"] = cur.execute(
                "SELECT a.method, a.outcome, a.error, a.cost_usd, a.started_at, a.finished_at "
                "FROM attempts a JOIN jobs j ON j.id = a.job_id WHERE j.document_id = %s "
                "ORDER BY a.started_at", (document_id,)
            ).fetchall()
        return row

    @app.get("/documents/{document_id}/pages/{number}.png", response_class=Response)
    def page_image(document_id: UUID, number: int) -> Response:
        """The page exactly as it was read, so saved positions line up with it."""
        with pool.connection() as conn:
            row = conn.execute(
                "SELECT sha256, suffix FROM documents WHERE id = %s", (document_id,)
            ).fetchone()
        try:
            images = pages.render(storage.path(*row)) if row else []
        except (ValueError, OSError, RuntimeError):
            images = []
        if not 0 <= number < len(images):
            raise HTTPException(404, "No such page.")
        out = io.BytesIO()
        images[number].save(out, format="PNG")
        return Response(out.getvalue(), media_type="image/png", headers={
            "Cache-Control": "private, max-age=3600", "X-Page-Count": str(len(images)),
        })

    @app.get("/reviews/waiting")
    def reviews_waiting() -> list[UUID]:
        with pool.connection() as conn:
            return review.waiting(conn)

    @app.post("/documents/{document_id}/review", status_code=201)
    def save_review(document_id: UUID, body: Review) -> dict:
        try:
            with pool.connection() as conn:
                saved = review.save(
                    conn, document_id, body.values, body.last_review, body.seconds,
                    None if body.items is None else [item.model_dump() for item in body.items],
                )
        except review.Invalid as e:
            raise HTTPException(422, {"fields": e.problems}) from e
        except review.Conflict as e:
            raise HTTPException(409, "Someone else has just reviewed this invoice.") from e
        if saved is None:
            raise HTTPException(404, "There is no result to review.")
        return {"id": saved}

    @app.get("/statistics")
    def statistics() -> dict:
        with pool.connection() as conn:
            return review.statistics(conn)

    @app.get("/export", response_model=None)
    def export(
        format: Literal["json", "csv"] = "json",
        what: Literal["invoices", "items"] = "invoices",
    ) -> list[dict] | Response:
        """JSON holds the line items inside each invoice. CSV has them in a file of their own."""
        with pool.connection() as conn:
            rows = review.finished(conn)
        if format == "json":
            return rows
        table = review.items_to_csv(rows) if what == "items" else review.to_csv(rows)
        return Response(table, media_type="text/csv; charset=utf-8", headers={
            "Content-Disposition": f'attachment; filename="{what}.csv"',
        })

    @app.post("/documents/{document_id}/retry", status_code=202)
    def retry(document_id: UUID) -> dict:
        with pool.connection() as conn:
            if not queue.retry(conn, document_id):
                raise HTTPException(409, "Only a failed document can be retried.")
        return {"id": document_id}

    return app
