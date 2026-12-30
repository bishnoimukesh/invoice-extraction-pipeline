"""Run one extractor over a dataset, within a budget, saving each result as it arrives."""

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import anthropic

from .dataset import Document
from .extract import Extraction, Extractor, ModelUnavailable
from .score import score_document

# These stop the run: every later document would fail the same way.
FATAL = (
    anthropic.AuthenticationError, anthropic.PermissionDeniedError, anthropic.NotFoundError,
    anthropic.BadRequestError, ModelUnavailable,
)


class Budget:
    """Reserve the most a call could cost before making it, so parallel calls cannot overspend."""

    def __init__(self, limit_usd: float):
        self.limit, self.spent, self.reserved = limit_usd, 0.0, 0.0
        self._lock = threading.Lock()

    def reserve(self, amount: float) -> bool:
        with self._lock:
            if amount and self.spent + self.reserved + amount > self.limit:
                return False
            self.reserved += amount
            return True

    def settle(self, reserved: float, actual: float) -> None:
        with self._lock:
            self.reserved -= reserved
            self.spent += actual


def run(
    extractor: Extractor, docs: list[Document], out: Path, budget: Budget, workers: int = 4
) -> tuple[list[dict], int]:
    """Return the rows for docs and how many the budget skipped. Saved rows are reused."""
    out.parent.mkdir(parents=True, exist_ok=True)
    done: dict[str, dict] = {}
    if out.exists():
        done = {r["id"]: r for r in map(json.loads, out.read_text(encoding="utf-8").splitlines())}
    todo = [d for d in docs if d.id not in done]
    lock, stop = threading.Lock(), threading.Event()

    def work(doc: Document) -> dict | None:
        if stop.is_set():
            return None
        reserved = 0.0
        result = None
        try:
            reserved = extractor.max_cost(doc.path)
            if not budget.reserve(reserved):
                reserved = 0.0
                return None
            result = extractor(doc.path)
        except FATAL:
            stop.set()
            raise
        except (anthropic.APIError, ValueError, OSError) as e:
            result = Extraction(values=None, error=f"{type(e).__name__}: {e}")
        finally:
            budget.settle(reserved, result.cost_usd if result else 0.0)
        row = {
            "id": doc.id, "model": extractor.name, "group": doc.group,
            "labels": doc.labels, "values": result.values, "quotes": result.quotes,
            "outcomes": score_document(doc.labels, result.values),
            "error": result.error, "cost_usd": result.cost_usd, "seconds": result.seconds,
            "input_tokens": result.input_tokens, "output_tokens": result.output_tokens,
        }
        with lock, out.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
        return row

    with ThreadPoolExecutor(workers) as pool:
        fresh = list(pool.map(work, todo))
    done |= {row["id"]: row for row in fresh if row}
    return [done[d.id] for d in docs if d.id in done], sum(row is None for row in fresh)
