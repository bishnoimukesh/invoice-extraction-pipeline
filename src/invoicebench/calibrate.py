"""Build examples from saved results, train the confidence model, and test it."""

import json
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

from . import dataset, ocr, pages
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


def split(examples: list[Example]) -> tuple[list[Example], list[Example]]:
    """Alternate whole layouts between training and choosing the threshold."""
    groups = sorted({e.group for e in examples})
    chosen = set(groups[::2])
    training = [e for e in examples if e.group in chosen]
    return training, [e for e in examples if e.group not in chosen]


def scored(model: ConfidenceModel, examples: list[Example]) -> list[tuple[float, bool]]:
    return [(model.score(e.field, e.facts), e.correct) for e in examples]


def fit(examples: list[Example], target: float, without: tuple[str, ...] = ()) -> ConfidenceModel:
    training, held = split(examples)
    model = train(training, without)
    model.threshold = choose_threshold(scored(model, held), target)
    return model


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
    everything = tuple(FACTS)

    def only(*keep: str) -> tuple[str, ...]:
        return tuple(name for name in everything if name not in keep)

    variants = {
        "All evidence": (),
        "Field type only": everything,
        "Second read only": only("second_read_agrees"),
        "Text match only": only("found", "quote_on_page", "value_on_page"),
        **{f"Without {name}": (name,) for name in everything},
    }
    return {name: evaluate(fit(dev, target, skip), test) for name, skip in variants.items()}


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
