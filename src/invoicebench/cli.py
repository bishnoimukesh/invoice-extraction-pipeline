import argparse
import json
import re
import sys
from pathlib import Path

import anthropic

from . import calibrate, cord, dataset, degrade, fatura, gate, generate, items
from .extract import ModelUnavailable, build
from .run import Budget, run
from .schema import FIELD_KINDS
from .score import summarise


def report(results: dict[str, dict]) -> str:
    lines = [
        "| Model | Invoices | Fields correct | Invoices fully correct (95% interval) "
        "| Failed | Cost per invoice | p95 time |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for name, s in results.items():
        low, high = s["perfect_ci"]
        each = s["cost_usd"] / s["documents"] if s["documents"] else 0
        lines.append(
            f"| {name} | {s['documents']} | {s['field_accuracy']:.1%} "
            f"| {s['perfect_documents']:.1%} ({low:.1%} to {high:.1%}) | {s['failed_documents']} "
            f"| ${each:.4f} | {s['p95_seconds']:.2f}s |"
        )
    lines += ["", "| Field | " + " | ".join(results) + " |", "| --- |" + " --- |" * len(results)]
    for field in FIELD_KINDS:
        cells = [s["per_field"].get(field) for s in results.values()]
        lines.append(
            f"| {field} | " + " | ".join("-" if c is None else f"{c:.1%}" for c in cells) + " |"
        )
    return "\n".join(lines)


def merge(folder: Path) -> dict[str, list[dict]]:
    """Combine result files with the same name from any subfolder, such as parallel parts."""
    rows: dict[str, dict[str, dict]] = {}
    for path in sorted(folder.rglob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            if row["id"] in rows.setdefault(path.stem, {}):
                raise ValueError(f"{row['id']} appears twice for {path.stem}")
            rows[path.stem][row["id"]] = row
    if len({frozenset(r) for r in rows.values()}) > 1:
        print("WARNING: the models were not measured on the same invoices.", file=sys.stderr)
    return {name: list(r.values()) for name, r in rows.items()}


def part(text: str) -> tuple[int, int]:
    index, count = map(int, text.split("/"))
    if not 1 <= index <= count:
        raise ValueError
    return index, count


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="invoicebench")
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("generate", help="create invoices with exact labels")
    make.add_argument("root", type=Path)
    make.add_argument("--count", type=int, default=60)
    make.add_argument("--seed", type=int, default=7)
    imp = commands.add_parser("import-fatura", help="convert the FATURA dataset")
    imp.add_argument("source", type=Path, help="the unzipped invoices_dataset_final folder")
    imp.add_argument("root", type=Path)
    imp.add_argument("--held-out", action="store_true", help="the ten layouts kept for final tests")
    imp.add_argument("--per-layout", type=int, default=5)
    receipts = commands.add_parser("import-cord", help="convert CORD receipts")
    receipts.add_argument("root", type=Path)
    receipts.add_argument("files", type=Path, nargs="+", help="the parquet files")
    receipts.add_argument("--count", type=int, default=200)
    worse = commands.add_parser("degrade", help="make a copy that looks like poor scans")
    worse.add_argument("source", type=Path)
    worse.add_argument("root", type=Path)
    build_facts = commands.add_parser("evidence", help="collect evidence for saved results")
    build_facts.add_argument("root", type=Path, help="the dataset the results came from")
    build_facts.add_argument("results", type=Path)
    build_facts.add_argument("--model", required=True, help="result file name without .jsonl")
    build_facts.add_argument("--second", help="another model's file name, as the second read")
    build_facts.add_argument("--out", type=Path, required=True)
    learn = commands.add_parser("calibrate", help="train the confidence model and test it")
    learn.add_argument("dev", type=Path)
    learn.add_argument("test", type=Path)
    learn.add_argument("--target", type=float, default=0.99)
    learn.add_argument("--chart", type=Path, help="also draw the trade-off as an SVG")
    learn.add_argument("--goal", type=float, default=0.99, help="line drawn on the chart")
    learn.add_argument("--extractor", required=True, help="the model these results came from")
    learn.add_argument("--second", help="the model used as the second read")
    learn.add_argument("--out", type=Path, required=True)
    bench = commands.add_parser("run", help="measure accuracy and cost for each model")
    bench.add_argument("root", type=Path)
    bench.add_argument("--models", nargs="+", default=["rules"],
                       help="rules, open/<model>, or a Claude model")
    bench.add_argument("--what", choices=["header", "items"], default="header",
                       help="read the header fields or the item table (open models only)")
    bench.add_argument("--limit", type=int, help="use only the first N invoices")
    bench.add_argument("--part", type=part, default=(1, 1), help="run a share, such as 2/4")
    bench.add_argument("--workers", type=int, default=4, help="invoices read at the same time")
    bench.add_argument("--max-cost", type=float, default=1.0, help="USD limit for this command")
    bench.add_argument("--effort", default="low", choices=["low", "medium", "high"])
    bench.add_argument("--out", type=Path, default=Path("runs/latest"),
                       help="results folder; use a new one after changing prompt or data")
    show = commands.add_parser("report", help="combine saved results into one table")
    show.add_argument("folder", type=Path)
    check = commands.add_parser("gate", help="fail when results are worse than the saved ones")
    check.add_argument("results", type=Path)
    check.add_argument("baseline", type=Path)
    check.add_argument("--model", required=True, help="result file name without .jsonl")
    check.add_argument("--steady", type=Path, help="with --save: an earlier run of the same code")
    check.add_argument("--save", action="store_true", help="accept these results as the baseline")
    args = parser.parse_args(argv)

    if args.command == "generate":
        generate.generate(args.root, args.count, args.seed)
        print(f"Wrote {args.count} invoices to {args.root}")
        return 0

    if args.command == "import-fatura":
        count = fatura.convert(args.source, args.root, args.held_out, args.per_layout)
        print(f"Wrote {count} invoices to {args.root}")
        return 0

    if args.command == "import-cord":
        print(f"Wrote {cord.convert(args.files, args.root, args.count)} receipts to {args.root}")
        return 0
    if args.command == "degrade":
        print(f"Wrote {degrade.degrade(args.source, args.root)} invoices to {args.root}")
        return 0
    if args.command == "evidence":
        second = calibrate.load_results(args.results, args.second) if args.second else None
        first = calibrate.load_results(args.results, args.model)
        examples = calibrate.build_examples(args.root, first, second)
        calibrate.save_examples(examples, args.out)
        wrong = sum(not e.correct for e in examples)
        print(f"Wrote {len(examples)} examples, {wrong} of them wrong, to {args.out}")
        return 0
    if args.command == "calibrate":
        dev, test = calibrate.load_examples(args.dev), calibrate.load_examples(args.test)
        if shared := {e.group for e in dev} & {e.group for e in test}:
            parser.error(f"these layouts are in both sets: {sorted(shared)}")
        model = calibrate.fit(dev, args.target)
        model.trained_on = args.dev.name
        model.extractor, model.second = args.extractor, args.second
        model.save(args.out)
        print(f"Threshold: {model.threshold}\n")
        print(calibrate.table(calibrate.compare(dev, test, args.target)))
        if args.chart:
            title = "Automating more fields costs accuracy"
            svg = calibrate.draw(dev, test, args.target, args.goal, title)
            args.chart.write_text(svg, encoding="utf-8")
        return 0
    if args.command == "gate":
        now = gate.snapshot(calibrate.load_results(args.results, args.model))
        if args.steady:
            now = gate.steady(now, json.loads(args.steady.read_text(encoding="utf-8")))
        if args.save:
            args.baseline.write_text(json.dumps(now) + "\n", encoding="utf-8", newline="\n")
            return 0
        good, message = gate.compare(json.loads(args.baseline.read_text(encoding="utf-8")), now)
        print(message)
        return 0 if good else 1
    if args.command == "report":
        merged = merge(args.folder)
        tables = {name: rows for name, rows in merged.items() if name.endswith("-items")}
        headers = {n: summarise(rows) for n, rows in merged.items() if n not in tables}
        if headers:
            print(report(headers))
        if tables:
            print(items.report(tables))
        return 0

    index, count = args.part
    docs = dataset.load(args.root)[: args.limit][index - 1 :: count]
    try:
        extractors = [build(name, args.effort) for name in args.models]
    except ValueError as e:
        parser.error(str(e))
    if args.what == "items":
        if not all(hasattr(e, "items") for e in extractors):
            parser.error("only open/<model> can read items")
        rows = {}
        try:
            for e in extractors:
                stem = re.sub(r"[^\w.-]+", "_", e.name) + "-items"
                rows[stem] = items.run(e, docs, args.out / f"{stem}.jsonl", args.workers)
        except ModelUnavailable as e:
            print(f"Stopped: {e}", file=sys.stderr)
            return 1
        print(items.report(rows))
        return 0
    budget, results, skipped = Budget(args.max_cost), {}, 0
    try:
        for extractor in extractors:
            stem = re.sub(r"[^\w.-]+", "_", extractor.name)
            if extractor.name.startswith("claude-"):
                stem += f"-{args.effort}"
            rows, missed = run(extractor, docs, args.out / f"{stem}.jsonl", budget, args.workers)
            results[extractor.name] = summarise(rows)
            skipped += missed
    except ModelUnavailable as e:
        print(f"Stopped: {e}", file=sys.stderr)
        return 1
    except anthropic.APIStatusError as e:
        print(f"Stopped: the API returned {e.status_code}: {e.message}", file=sys.stderr)
        return 1
    except TypeError as e:  # The SDK raises this when it finds no credentials.
        if "authentication method" not in str(e):
            raise
        print("Stopped: no Claude credentials. Set ANTHROPIC_API_KEY.", file=sys.stderr)
        return 1
    text = report(results)
    (args.out / "report.md").write_text(text + "\n", encoding="utf-8")
    print(text)
    print(f"\nSpent ${budget.spent:.4f} of the ${args.max_cost:.2f} limit.")
    if skipped:
        print(f"INCOMPLETE: the cost limit skipped {skipped} invoices.", file=sys.stderr)
        return 2
    return 0
