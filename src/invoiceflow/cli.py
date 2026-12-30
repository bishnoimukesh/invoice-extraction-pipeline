import argparse
import logging
import signal

import uvicorn

from invoicebench.extract import PRICES, ClaudeExtractor, RulesExtractor

from .api import create_app
from .config import Config
from .storage import LocalStorage
from .worker import Worker


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="invoiceflow")
    commands = parser.add_subparsers(dest="command", required=True)
    api = commands.add_parser("api", help="serve the upload page and API")
    api.add_argument("--host", default="127.0.0.1", help="there is no login, so keep this local")
    api.add_argument("--port", type=int, default=8000)
    commands.add_parser("worker", help="process waiting invoices")
    args = parser.parse_args(argv)
    config = Config()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

    if args.command == "api":
        uvicorn.run(create_app(config), host=args.host, port=args.port)
        return 0

    if config.extractor != "rules" and config.extractor not in PRICES:
        parser.error(f"EXTRACTOR must be one of: rules, {', '.join(PRICES)}")
    extractor = (
        RulesExtractor() if config.extractor == "rules" else ClaudeExtractor(config.extractor)
    )
    worker = Worker(
        config.database_url, LocalStorage(config.storage), extractor, config.max_daily_cost_usd
    )
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_: worker.stop.set())
    worker.run()
    return 0
