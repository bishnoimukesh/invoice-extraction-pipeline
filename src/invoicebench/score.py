"""Compare extracted values with labels and summarise the result."""

import math
from collections import Counter
from collections.abc import Iterable

from .normalize import canonical
from .schema import FIELD_KINDS

CORRECT = ("correct", "correct_absent")


def outcome(field: str, label: str | None, value: str | None) -> str:
    kind = FIELD_KINDS[field]
    want, got = canonical(kind, label), canonical(kind, value)
    if want is None:
        return "correct_absent" if got is None else "invented"
    if got is None:
        return "missed"
    return "correct" if want == got else "wrong"


def score_document(labels: dict, values: dict | None) -> dict[str, str]:
    """A failed document counts as wrong on every labelled field, so failures cannot hide."""
    if values is None:
        return dict.fromkeys(labels, "failed")
    return {field: outcome(field, label, values.get(field)) for field, label in labels.items()}


def wilson(successes: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p = successes / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def percentile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q * len(ordered)) - 1)] if ordered else 0.0


def summarise(rows: Iterable[dict]) -> dict:
    rows = list(rows)
    per_field: dict[str, Counter] = {field: Counter() for field in FIELD_KINDS}
    perfect = 0
    for row in rows:
        for field, result in row["outcomes"].items():
            per_field[field][result] += 1
        perfect += all(result in CORRECT for result in row["outcomes"].values())
    totals = sum(per_field.values(), Counter())
    n = totals.total()
    correct = sum(totals[k] for k in CORRECT)
    return {
        "documents": len(rows),
        "failed_documents": sum(row["error"] is not None for row in rows),
        "fields": n,
        "field_accuracy": correct / n if n else 0.0,
        # The interval is per invoice, because fields on one invoice tend to fail together.
        "perfect_documents": perfect / len(rows) if rows else 0.0,
        "perfect_ci": wilson(perfect, len(rows)),
        "outcomes": dict(totals),
        "per_field": {
            field: sum(c[k] for k in CORRECT) / c.total()
            for field, c in per_field.items() if c.total()
        },
        "cost_usd": sum(row["cost_usd"] for row in rows),
        "p95_seconds": percentile([row["seconds"] for row in rows], 0.95),
    }
