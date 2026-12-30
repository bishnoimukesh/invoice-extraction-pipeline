"""A real worker process with a slow extractor, for the crash test to kill."""

import sys
import time
from pathlib import Path

from invoicebench.extract import Extraction
from invoiceflow.judge import Verdict
from invoiceflow.storage import LocalStorage
from invoiceflow.worker import Worker


class Slow:
    name = "slow"

    def max_cost(self, path):
        return 0.0

    def __call__(self, path):
        time.sleep(0.15)
        return Extraction(values={"total": path.read_bytes().decode()})


def judge(path, first, second):
    return Verdict({"total": {"value": first.values["total"]}}, "needs_review", "test")


if __name__ == "__main__":
    Worker(sys.argv[1], LocalStorage(Path(sys.argv[2])), Slow(), judge, lease_seconds=0.6,
           poll_seconds=0.05).run()
