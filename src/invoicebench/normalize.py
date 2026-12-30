"""Turn differently written but equal values into the same form before comparing them."""

import re
import unicodedata
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

DATE_FORMATS = (
    "%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%B %d, %Y", "%b %d, %Y",
    "%d-%b-%Y", "%d-%B-%Y", "%d.%m.%Y", "%b %d,%Y", "%B %d,%Y",
)
SYMBOLS = {"$": "USD", "€": "EUR", "£": "GBP", "₹": "INR"}


def money(raw: str) -> Decimal | None:
    """Parse 1,234.50, 1.234,50, 1 234,50 and (12.00). Return None if it is not one number."""
    s = re.sub(r"^[A-Za-z]{3}\b|\b[A-Za-z]{3}$|[$€£₹]", "", raw.strip()).strip()
    s = re.sub(r"(?<=\d)[\s'](?=\d{3}(?!\d))", "", s)  # Spaces are allowed only as grouping.
    negative = s.startswith("-") or (s.startswith("(") and s.endswith(")"))
    s = s.strip("()-+")
    if not re.fullmatch(r"\d[\d.,]*", s):
        return None
    last = max(s.rfind("."), s.rfind(","))
    if last >= 0:
        sep, digits_after = s[last], len(s) - last - 1
        other = "," if sep == "." else "."
        # One separator followed by exactly three digits is grouping: 1,234 means 1234.
        grouping = s.count(sep) > 1 or (digits_after == 3 and other not in s)
        if grouping:
            s = s.replace(".", "").replace(",", "")
        else:
            s = s[:last].replace(".", "").replace(",", "") + "." + s[last + 1 :]
    try:
        value = Decimal(s)
    except InvalidOperation:
        return None
    return -value if negative else value


def parse_date(raw: str) -> date | None:
    """Parse unambiguous dates only. 03/04/2024 could be March or April, so it returns None."""
    s = " ".join(raw.split())
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", s)
    if m:
        a, b, year = map(int, m.groups())
        try:
            if a > 12 or a == b:
                return date(year, b, a)
            if b > 12:
                return date(year, a, b)
        except ValueError:
            return None
    return None


def text(raw: str) -> str:
    s = unicodedata.normalize("NFKC", raw).casefold()
    return " ".join(re.sub(r"[^\w\s]", " ", s).split())


def canonical(kind: str, raw: str | None) -> object | None:
    """Canonical value for comparison. Unparseable values fall back to cleaned text."""
    if raw is None or not raw.strip():
        return None
    if kind == "money":
        parsed = money(raw)
        return parsed if parsed is not None else text(raw)
    if kind == "date":
        return parse_date(raw) or raw.strip()
    if kind == "currency":
        s = raw.strip()
        return SYMBOLS.get(s, s.upper())
    if kind == "id":
        return re.sub(r"\s", "", raw).lstrip("#").upper()
    return text(raw)
