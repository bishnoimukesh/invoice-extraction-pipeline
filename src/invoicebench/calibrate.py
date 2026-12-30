"""Build examples from saved results, train the confidence model, and test it."""

import json
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

from . import chart, dataset, ocr, pages
from .confidence import (
    ConfidenceModel,
    Example,
    calibration_error,
    choose_threshold,
    is_correct,
    ranking,
    train,
)
from .evidence import FACTS, facts
from .score import wilson


def _only(*keep: str) -> tuple[str, ...]:
    return tuple(name for name in FACTS if name not in keep)


BASELINES = {  # Each is a list of the facts to leave out.
    "Second read only": _only("second_read_agrees"),
    "Text match only": _only("found", "quote_on_page", "value_on_page"),
}


def load_results(folder: Path, stem: str) -> dict[str, dict]:
    """Rows for one model from every part of a run."""
    rows = {}
    for path in sorted(folder.rglob(f"{stem}.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            rows[row["id"]] = row
    if not rows:
        raise ValueError(f"no {stem}.jsonl under {folder}")
    return rows


def build_examples(root: Path, first: dict, second: dict | None, workers: int = 2) -> list[Example]:
    """One example per labelled field of every invoice that the first model could read.

    Failed invoices are left out: they have no values to score and always go to a person.
    """
    docs = [d for d in dataset.load(root) if d.id in first and first[d.id]["values"] is not None]

    def work(doc: dataset.Document) -> list[Example]:
        row = first[doc.id]
        other = second.get(doc.id, {}).get("values") if second else None
        lines = ocr.read(pages.render(doc.path))
        return [
            Example(
                doc.id, doc.group, field,
                facts(field, row["values"], row["quotes"] or {}, lines, other),
                is_correct(outcome),
            )
            for field, outcome in row["outcomes"].items()
        ]

    with ThreadPoolExecutor(workers) as pool:
        return [example for batch in pool.map(work, docs) for example in batch]


def save_examples(examples: list[Example], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(asdict(e)) + "\n" for e in examples), encoding="utf-8")


def load_examples(path: Path) -> list[Example]:
    return [Example(**json.loads(x)) for x in path.read_text(encoding="utf-8").splitlines()]


def folds(examples: list[Example], count: int = 5) -> list[tuple[list[Example], list[Example]]]:
    """Split into training and held-out parts, keeping each layout on one side."""
    groups = sorted({e.group for e in examples})
    parts = [set(groups[i::count]) for i in range(min(count, len(groups)))]
    return [
        ([e for e in examples if e.group not in part], [e for e in examples if e.group in part])
        for part in parts
    ]


def scored(model: ConfidenceModel, examples: list[Example]) -> list[tuple[float, bool]]:
    return [(model.score(e.field, e.facts), e.correct) for e in examples]


def fit(examples: list[Example], target: float, without: tuple[str, ...] = ()) -> ConfidenceModel:
    """Choose the threshold from scores given to unseen layouts, then train on everything."""
    unseen = [
        point for training, held in folds(examples)
        for point in scored(train(training, without), held)
    ]
    model = train(examples, without)
    model.threshold = choose_threshold(unseen, target)
    return model


def curve(points: list[tuple[float, bool]]) -> list[tuple[float, float]]:
    """Share approved and accuracy of the approved, from the strictest threshold to none."""
    ordered = sorted(points, key=lambda p: -p[0])
    out, right = [], 0
    for i, (score, correct) in enumerate(ordered, 1):
        right += correct
        if i == len(ordered) or ordered[i][0] < score:
            out.append((i / len(ordered), right / i))
    return out


def evaluate(model: ConfidenceModel, examples: list[Example]) -> dict:
    trusted = [e for e in examples if model.trusts(e.field, e.facts)]
    right = sum(e.correct for e in trusted)
    by_document = defaultdict(list)
    for e in examples:
        by_document[e.document].append(model.trusts(e.field, e.facts))
    points = scored(model, examples)
    return {
        "fields": len(examples),
        "accuracy_without_scores": sum(e.correct for e in examples) / len(examples),
        "approved": len(trusted) / len(examples),
        "approved_fields": len(trusted),
        "approved_accuracy": right / len(trusted) if trusted else None,
        "approved_ci": wilson(right, len(trusted)),
        "documents_without_review": sum(map(all, by_document.values())) / len(by_document),
        "calibration_error": calibration_error(points),
        "auc": ranking(points),
    }


def compare(dev: list[Example], test: list[Example], target: float) -> dict[str, dict]:
    """The full model, simple alternatives, and the full model without each fact in turn."""
    variants = {
        "All evidence": (), "Field type only": tuple(FACTS), **BASELINES,
        **{f"Without {name}": (name,) for name in FACTS},
    }
    return {name: evaluate(fit(dev, target, skip), test) for name, skip in variants.items()}


def draw(
    dev: list[Example], test: list[Example], target: float, goal: float, title: str
) -> str:
    models = {"All evidence": fit(dev, target)}
    models |= {name: train(dev, skip) for name, skip in BASELINES.items()}
    result = evaluate(models["All evidence"], test)
    chosen = None
    if result["approved_fields"]:
        chosen = (result["approved"], result["approved_accuracy"])
    curves = {name: curve(scored(model, test)) for name, model in models.items()}
    return chart.tradeoff(curves, goal, title, chosen)


def table(results: dict[str, dict]) -> str:
    def percent(value: float | None) -> str:
        return "-" if value is None else f"{value:.1%}"

    lines = [
        "| Version | Fields approved | Accuracy of approved (95% interval) "
        "| Invoices with no review | Calibration error | AUC |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for name, r in results.items():
        low, high = r["approved_ci"]
        interval = f" ({low:.1%} to {high:.1%})" if r["approved_fields"] else ""
        auc = "-" if r["auc"] is None else f"{r['auc']:.3f}"
        lines.append(
            f"| {name} | {percent(r['approved'])} | {percent(r['approved_accuracy'])}{interval} "
            f"| {percent(r['documents_without_review'])} | {r['calibration_error']:.3f} | {auc} |"
        )
    return "\n".join(lines)
