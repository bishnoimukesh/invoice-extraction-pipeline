"""Turn evidence into a measured chance of being correct, and choose when to trust it.

The model is a logistic regression stored as plain JSON, so every score can be explained and
nothing unsafe is loaded. scikit-learn is needed only for training.
"""

import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path

from .evidence import FACTS
from .schema import FIELD_KINDS
from .score import CORRECT, wilson

INPUTS = (*FACTS, *(f"field:{name}" for name in FIELD_KINDS))


@dataclass
class Example:
    document: str
    group: str
    field: str
    facts: dict[str, float]
    correct: bool


@dataclass
class ConfidenceModel:
    weights: dict[str, float]
    bias: float
    threshold: float | None = None  # None means nothing is trusted without a person.
    trained_on: str = ""
    # The scores describe one extractor and one second reader, and mean nothing for others.
    extractor: str = ""
    second: str | None = None
    fields: list[str] | None = None  # The fields it was trained on. It never approves others.

    def score(self, field: str, facts: dict[str, float]) -> float:
        z = self.bias + self.weights.get(f"field:{field}", 0.0)
        z += sum(self.weights.get(name, 0.0) * value for name, value in facts.items())
        return 1 / (1 + math.exp(-max(-30.0, min(30.0, z))))

    def trusts(self, field: str, facts: dict[str, float]) -> bool:
        if self.threshold is None or (self.fields is not None and field not in self.fields):
            return False
        return self.score(field, facts) >= self.threshold

    def save(self, path: Path) -> None:
        path.write_text(json.dumps(asdict(self), indent=2) + "\n", encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "ConfidenceModel":
        return cls(**json.loads(path.read_text(encoding="utf-8")))


def train(examples: list[Example], without: tuple[str, ...] = ()) -> ConfidenceModel:
    from sklearn.linear_model import LogisticRegression

    if len({e.correct for e in examples}) < 2:
        raise ValueError("training needs both correct and incorrect examples")
    names = [n for n in INPUTS if n not in without]
    rows = [[{**e.facts, f"field:{e.field}": 1.0}.get(n, 0.0) for n in names] for e in examples]
    # No class weighting: it would make the scores wrong as probabilities.
    fitted = LogisticRegression(max_iter=5000).fit(rows, [e.correct for e in examples])
    weights = dict(zip(names, map(float, fitted.coef_[0]), strict=True))
    return ConfidenceModel(
        weights, float(fitted.intercept_[0]), fields=sorted({e.field for e in examples})
    )


def choose_threshold(scored: list[tuple[float, bool]], target: float) -> float | None:
    """The lowest threshold whose accuracy is at least the target, allowing for luck.

    It uses the low end of the 95% interval, not the average, so a small sample cannot look safe
    by chance. None when no threshold is good enough.
    """
    ordered = sorted(scored, key=lambda s: -s[0])
    best, right = None, 0
    for i, (score, correct) in enumerate(ordered, 1):
        right += correct
        last_of_tie = i == len(ordered) or ordered[i][0] < score
        if last_of_tie and wilson(right, i)[0] >= target:
            best = score
    return best


def calibration_error(scored: list[tuple[float, bool]], bins: int = 10) -> float:
    """Average gap between the score and the real accuracy, over equal-width bins."""
    groups: dict[int, list[tuple[float, bool]]] = {}
    for score, correct in scored:
        groups.setdefault(min(int(score * bins), bins - 1), []).append((score, correct))
    return sum(
        abs(sum(s for s, _ in g) - sum(c for _, c in g)) for g in groups.values()
    ) / max(len(scored), 1)


def ranking(scored: list[tuple[float, bool]]) -> float | None:
    """Chance that a correct value scores above a wrong one (AUC). 0.5 is guessing."""
    right = [s for s, c in scored if c]
    wrong = [s for s, c in scored if not c]
    if not right or not wrong:
        return None
    wins = sum((r > w) + 0.5 * (r == w) for r in right for w in wrong)
    return wins / (len(right) * len(wrong))


def is_correct(outcome: str) -> bool:
    return outcome in CORRECT
