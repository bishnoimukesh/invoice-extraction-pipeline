"""Facts that suggest whether an extracted value is right. The model's own opinion is not one.

Every fact is a number. Most are 1 (supports the value), 0 (speaks against it) or 0.5 (unknown).
"""

import re
from decimal import Decimal

from rapidfuzz import fuzz

from .normalize import canonical, money, parse_date
from .ocr import Line
from .schema import FIELD_KINDS

UNKNOWN = 0.5
KEYWORDS = {
    "invoice_number": r"invoice\s*(no|num|id|#|ref)|\bref\b|bill\s*no",
    "issue_date": r"(?<!due )\bdate|issued",
    "due_date": r"\bdue\b|payable by|pay before|pay by",
    "vendor_name": r"\bfrom\b|seller|vendor",
    "buyer_name": r"bill.?to|buyer|customer|sold.?to|invoice to",
    "currency": r"[$€£₹]|\b(usd|eur|gbp|inr)\b",
    "subtotal": r"sub.?total|\bnet\b|before tax",
    "tax": r"\btax\b(?! invoice)|\bvat\b|\bgst\b|\bppn\b|\bpb1\b|\bpajak\b",
    "total": r"(?<!sub)(?<!sub.)\btotal\b|amount.due|balance.due",
}
KEYWORDS = {field: re.compile(pattern, re.IGNORECASE) for field, pattern in KEYWORDS.items()}
# Amounts that are easily taken for the tax or the total. The words in Indonesian are from CORD.
OTHER_AMOUNTS = re.compile(
    r"service|\bsvc\b|disc|rounding|\bcash\b|\btunai\b|change|kembali|\bcard\b|debit|tender|paid",
    re.IGNORECASE,
)
# 12.50, 1,234.50 and 60.000 (sixty thousand). Plain 91000 is only matched against a known value,
# because house numbers and codes look the same.
AMOUNT = re.compile(
    r"(?<![\w.,/-])(?:\d{1,3}(?:[., ]\d{3})+(?:[.,]\d{2})?|\d+[.,]\d{2})(?![\w/-]|[.,]\d)"
)
DATE = re.compile(
    r"\d{4}-\d{2}-\d{2}|\d{1,2}[./]\d{1,2}[./]\d{4}|\d{1,2}[ -][A-Za-z]{3,9}[ -]\d{4}"
    r"|[A-Za-z]{3,9} \d{1,2}, ?\d{4}"
)
FACTS = (
    "found", "quote_on_page", "quote_gives_value", "value_on_page", "clear_print",
    "label_nearby", "no_other_label", "single_candidate", "sums_agree", "second_read_agrees",
)


def candidates(kind: str, text: str) -> set:
    """Values of one kind that appear in a piece of text."""
    if kind == "money":
        return {v for s in AMOUNT.findall(text) if (v := money(s)) is not None}
    if kind == "date":
        return {v for s in DATE.findall(text) if (v := parse_date(s))}
    if kind == "currency":
        return {canonical(kind, s) for s in re.findall(r"[$€£₹]|\b(?:USD|EUR|GBP|INR)\b", text)}
    return set()


def _squash(text: str) -> str:
    return re.sub(r"[\W_]", "", text).casefold()


def contains(kind: str, value: str, text: str) -> bool:
    if kind == "money":
        amount = canonical(kind, value)
        if amount in candidates(kind, text):
            return True
        whole = isinstance(amount, Decimal) and amount == int(amount)
        return whole and bool(re.search(rf"(?<!\d){abs(int(amount))}(?!\d)", text))
    if kind in ("date", "currency"):
        return canonical(kind, value) in candidates(kind, text)
    needle = _squash(value)
    return bool(needle) and needle in _squash(text)


def locate(field: str, value: str | None, quote: str | None, lines: list[Line]) -> Line | None:
    """The line that best shows where the value came from."""
    if value is None or not lines:
        return None

    def rank(line: Line) -> tuple:
        return (
            contains(FIELD_KINDS[field], value, line.text),
            bool(KEYWORDS[field].search(line.text)),
            fuzz.ratio(quote or value, line.text),
        )

    best = max(lines, key=rank)
    return best if rank(best)[0] or fuzz.partial_ratio(quote or value, best.text) >= 80 else None


def _near(line: Line, lines: list[Line], pattern: re.Pattern) -> bool:
    """Is there a matching label on the same line, to the left, or just above?"""
    left, top, right, bottom = line.box
    height = max(bottom - top, 0.005)
    for other in lines:
        if other.page != line.page or not pattern.search(other.text):
            continue
        o_left, o_top, o_right, o_bottom = other.box
        beside = abs((o_top + o_bottom) - (top + bottom)) / 2 < height and o_left <= left
        above = 0 <= top - o_top < 3 * height and o_left < right and o_right > left
        if beside or above:
            return True
    return False


def _beside(line: Line, lines: list[Line], pattern: re.Pattern) -> bool:
    """Is there a matching label on the same line or to its left?"""
    left, top, _, bottom = line.box
    return any(
        o.page == line.page and pattern.search(o.text) and o.box[0] <= left
        and abs(o.box[1] + o.box[3] - top - bottom) < bottom - top
        for o in lines
    )


def sums_agree(values: dict[str, str | None]) -> float:
    amounts = [canonical("money", values.get(f)) for f in ("subtotal", "tax", "total")]
    if not all(isinstance(a, Decimal) for a in amounts):
        return UNKNOWN
    subtotal, tax, total = amounts  # On some receipts the subtotal already includes the tax.
    return float(min(abs(subtotal + tax - total), abs(subtotal - total)) <= Decimal("0.02"))


def facts(
    field: str, values: dict, quotes: dict, lines: list[Line], second: dict | None = None
) -> dict[str, float]:
    kind = FIELD_KINDS[field]
    value, quote = values.get(field), quotes.get(field)
    page = "\n".join(line.text for line in lines)
    out = dict.fromkeys(FACTS, UNKNOWN)
    out["found"] = float(value is not None)
    if second is not None:
        out["second_read_agrees"] = float(
            canonical(kind, value) == canonical(kind, second.get(field))
        )
    if value is None:
        # A label on the page with no value extracted suggests that something was missed.
        out["label_nearby"] = float(not KEYWORDS[field].search(page))
        return out
    if quote:
        out["quote_on_page"] = fuzz.partial_ratio(_squash(quote), _squash(page)) / 100
        out["quote_gives_value"] = float(contains(kind, value, quote))
    else:
        out["quote_on_page"] = out["quote_gives_value"] = 0.0
    out["value_on_page"] = float(contains(kind, value, page))
    line = locate(field, value, quote, lines)
    out["clear_print"] = line.score if line else 0.0
    out["label_nearby"] = float(line is not None and _near(line, lines, KEYWORDS[field]))
    if kind == "money" and line is not None:
        out["no_other_label"] = float(not _beside(line, lines, OTHER_AMOUNTS))
    if found := candidates(kind, page):
        out["single_candidate"] = 1 / len(found)
    if field in ("subtotal", "tax", "total"):
        out["sums_agree"] = sums_agree(values)
    return out
