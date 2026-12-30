import os
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str):
    return field(default_factory=lambda: os.environ.get(name, default))


@dataclass(frozen=True)
class Config:
    database_url: str = _env(
        "DATABASE_URL", "postgresql://invoices:invoices@127.0.0.1:5432/invoices"
    )
    storage: Path = field(default_factory=lambda: Path(os.environ.get("STORAGE", "data/files")))
    extractor: str = _env("EXTRACTOR", "rules")
    second_extractor: str = _env("SECOND_EXTRACTOR", "")
    confidence_model: str = _env("CONFIDENCE_MODEL", "")
    line_items: bool = field(default_factory=lambda: os.environ.get("LINE_ITEMS", "") == "1")
    max_daily_cost_usd: float = field(
        default_factory=lambda: float(os.environ.get("MAX_DAILY_COST_USD", "1"))
    )
