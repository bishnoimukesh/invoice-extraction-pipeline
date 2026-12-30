import argparse
import logging
import signal
from pathlib import Path

import psycopg
import uvicorn

from invoicebench.confidence import ConfidenceModel
from invoicebench.extract import build

from . import demo, labels
from .api import create_app
from .config import Config
from .judge import Judge
from .storage import LocalStorage
from .worker import Worker


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="invoiceflow")
    commands = parser.add_subparsers(dest="command", required=True)
    api = commands.add_parser("api", help="serve the upload page and API")
    api.add_argument("--host", default="127.0.0.1", help="there is no login, so keep this local")
    api.add_argument("--port", type=int, default=8000)
    commands.add_parser("worker", help="process waiting invoices")
    sample = commands.add_parser("demo", help="write a copy of the review screen without a server")
    sample.add_argument("invoices", nargs="+", type=Path, help="these become public with the demo")
    sample.add_argument("--out", type=Path, required=True)
    learn = commands.add_parser("labels", help="save reviews as labelled data for the benchmark")
    learn.add_argument("out", type=Path, help="keep this private: it holds your invoices")
    args = parser.parse_args(argv)
    config = Config()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

    if args.command == "demo":
        demo.build(args.invoices, args.out)
        return 0
    if args.command == "labels":
        with psycopg.connect(config.database_url, autocommit=True) as conn:
            counts = labels.export(conn, LocalStorage(config.storage), args.out)
        print(", ".join(f"{count} {name}" for name, count in counts.items()))
        return 0
    if args.command == "api":
        uvicorn.run(create_app(config), host=args.host, port=args.port)
        return 0

    try:
        extractor = build(config.extractor)
        second = build(config.second_extractor) if config.second_extractor else None
    except ValueError as e:
        parser.error(f"EXTRACTOR: {e}")
    if config.line_items and not hasattr(extractor, "items"):
        parser.error("LINE_ITEMS: only open/<model> extractors read line items")
    model = ConfidenceModel.load(Path(config.confidence_model)) if config.confidence_model else None
    judge = Judge(model, extractor.name, second.name if second else None)
    if judge.model is None:
        logging.warning("No confidence model fits these extractors: a person checks every invoice.")
    worker = Worker(
        config.database_url, LocalStorage(config.storage), extractor, judge, second,
        config.line_items, config.max_daily_cost_usd,
    )
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_: worker.stop.set())
    worker.run()
    return 0
