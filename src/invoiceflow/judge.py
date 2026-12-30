"""Decide which values can be approved without a person."""

import random
from dataclasses import dataclass
from pathlib import Path

from invoicebench import ocr, pages
from invoicebench.confidence import ConfidenceModel
from invoicebench.evidence import facts, locate
from invoicebench.extract import Extraction
from invoicebench.schema import FIELD_KINDS

AUDIT_SHARE = 0.05


@dataclass
class Verdict:
    fields: dict[str, dict]
    status: str  # "approved" or "needs_review"
    reason: str


class Judge:
    """Without a confidence model made for these exact extractors, a person checks everything."""

    def __init__(
        self, model: ConfidenceModel | None, extractor: str, second: str | None = None,
        audit_share: float = AUDIT_SHARE, rng: random.Random | None = None,
    ):
        fits = model is not None and (model.extractor, model.second) == (extractor, second)
        self.model = model if fits else None
        self.audit_share = audit_share
        self.rng = rng or random.Random()

    def __call__(self, path: Path, first: Extraction, second: Extraction | None) -> Verdict:
        lines = ocr.read(pages.render(path))
        quotes = first.quotes or {}
        other = second.values if second else None
        fields, doubtful = {}, []
        for name in FIELD_KINDS:
            value = first.values.get(name)
            found = facts(name, first.values, quotes, lines, other)
            line = locate(name, value, quotes.get(name), lines)
            trusted = self.model is not None and self.model.trusts(name, found)
            if not trusted:
                doubtful.append(name)
            fields[name] = {
                "value": value,
                "quote": quotes.get(name),
                "confidence": round(self.model.score(name, found), 4) if self.model else None,
                "trusted": trusted,
                "evidence": found,
                "place": {"page": line.page, "box": line.box} if line else None,
            }
        if self.model is None:
            return Verdict(fields, "needs_review", "no confidence score yet, so a person checks it")
        if doubtful:
            return Verdict(fields, "needs_review", "doubtful: " + ", ".join(doubtful))
        if self.rng.random() < self.audit_share:  # Otherwise confident mistakes stay hidden.
            return Verdict(fields, "needs_review", "random check")
        return Verdict(fields, "approved", "every field is above the threshold")
