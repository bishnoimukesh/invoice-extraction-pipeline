import logging
import random
import threading

import anthropic
import psycopg

from invoicebench.extract import Extraction, Extractor
from invoicebench.run import FATAL

from . import queue
from .storage import LocalStorage

log = logging.getLogger("invoiceflow.worker")
BUDGET_WAIT = 600.0


class Worker:
    def __init__(
        self, database_url: str, storage: LocalStorage, extractor: Extractor,
        daily_limit: float = 1.0, lease_seconds: float = 60.0, poll_seconds: float = 1.0,
        retry_base: float = 2.0,
    ):
        self.url, self.storage, self.extractor = database_url, storage, extractor
        self.daily_limit, self.lease, self.poll = daily_limit, lease_seconds, poll_seconds
        self.retry_base = retry_base
        self.stop = threading.Event()

    def run(self) -> None:
        """Work until stop is set. The job in progress is finished first."""
        with psycopg.connect(self.url, autocommit=True) as conn:
            while not self.stop.is_set():
                if not self.step(conn):
                    self.stop.wait(self.poll)

    def step(self, conn: psycopg.Connection) -> bool:
        """Handle one job. False when nothing was waiting."""
        job = queue.claim(conn, self.extractor.name, self.lease)
        if job is None:
            return False
        done = threading.Event()
        beat = threading.Thread(target=self._keep_lease, args=(job, done), daemon=True)
        beat.start()
        try:
            self._handle(conn, job)
        finally:
            done.set()
            beat.join()
        return True

    def _keep_lease(self, job: queue.Job, done: threading.Event) -> None:
        """Renew on a separate connection while the main thread waits for the model."""
        try:
            with psycopg.connect(self.url, autocommit=True) as conn:
                while not done.wait(self.lease / 3):
                    if not queue.renew(conn, job, self.lease):
                        return
        except psycopg.Error:
            log.warning("job %s: could not renew the lease; another worker may take it", job.id)

    def _handle(self, conn: psycopg.Connection, job: queue.Job) -> None:
        path = self.storage.path(job.sha256, job.suffix)
        most = 0.0
        try:
            most = self.extractor.max_cost(path)
            if not queue.reserve(conn, job, most, self.daily_limit):
                log.warning("job %s: waiting, the daily cost limit is reached", job.id)
                queue.put_back(conn, job, "waiting for the daily cost limit", BUDGET_WAIT)
                return
            result = self.extractor(path)
        except FATAL as e:
            # Wrong key, unknown model or a bad request: every document would fail, so stop.
            queue.put_back(conn, job, f"worker stopped: {type(e).__name__}", 0)
            raise
        except anthropic.APIConnectionError as e:
            # Includes timeouts. The call may have been billed, so count its highest possible cost.
            result = Extraction(
                values=None, error=type(e).__name__, retryable=True, cost_usd=most
            )
        except anthropic.APIError as e:
            result = Extraction(values=None, error=type(e).__name__, retryable=True)
        except (ValueError, OSError) as e:
            result = Extraction(values=None, error=str(e) or type(e).__name__)
        except Exception as e:
            log.exception("job %s: unexpected error", job.id)
            result = Extraction(
                values=None, error=f"unexpected {type(e).__name__}", retryable=True, cost_usd=most
            )

        if result.values is not None:
            if not queue.finish(conn, job, self.extractor.name, result):
                log.warning("job %s: lease lost, result discarded", job.id)
            return
        wait = None
        if result.retryable and job.attempt < job.max_attempts:
            wait = self.retry_base * 2 ** (job.attempt - 1) * random.uniform(0.5, 1.5)
        log.info("job %s: attempt %s failed: %s", job.id, job.attempt, result.error)
        queue.fail(conn, job, result, wait)
