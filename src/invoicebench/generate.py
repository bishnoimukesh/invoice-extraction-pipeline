"""Generate invoices whose labels are exact by construction.

They are for development and tests. They are far cleaner than real scans, so accuracy on
them must never be reported as the project's result.
"""

import json
import random
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

VENDORS = ["Northwind Paper Ltd", "Harbour & Finch", "Kestrel Tooling GmbH", "Blue Quarry Inc."]
BUYERS = ["Maple Street Clinic", "Orchard Logistics", "Tern Analytics LLC", "Pike Foods Co."]
ITEMS = ["Copier paper", "Steel bracket", "Design review", "Freight", "Safety gloves", "Site visit"]
CURRENCIES = {"USD": "$", "EUR": "€", "GBP": "£"}
LAYOUTS = ("classic", "compact", "tricky")
CENT = Decimal("0.01")


def _amount(value: Decimal, european: bool) -> str:
    s = f"{value:,.2f}"
    return s.translate(str.maketrans(",.", ".,")) if european else s


def _make(rng: random.Random, layout: str) -> tuple[dict, dict]:
    issued = date(2024, 1, 1) + timedelta(days=rng.randrange(700))
    due = issued + timedelta(days=rng.choice([14, 30, 45]))
    rows = [
        (name, rng.randint(1, 20), Decimal(rng.randint(500, 90000)) / 100)
        for name in rng.sample(ITEMS, rng.randint(1, 4))
    ]
    subtotal = sum((q * p for _, q, p in rows), Decimal(0))
    rate = rng.choice([Decimal("0.05"), Decimal("0.19"), Decimal("0.20")])
    tax = (subtotal * rate).quantize(CENT)
    currency = rng.choice(list(CURRENCIES))
    has_due = layout != "tricky" or rng.random() < 0.5
    labels = {
        "invoice_number": f"{rng.choice(['INV', 'A', 'SI'])}-{rng.randint(1000, 99999)}",
        "issue_date": issued.isoformat(),
        "due_date": due.isoformat() if has_due else None,
        "vendor_name": rng.choice(VENDORS),
        "buyer_name": rng.choice(BUYERS),
        "currency": currency,
        "subtotal": str(subtotal),
        "tax": str(tax),
        "total": str(subtotal + tax),
    }
    extra = {
        "rows": rows, "issued": issued, "due": due if has_due else None,
        "order": f"PO-{rng.randint(1000, 99999)}",
        "previous": Decimal(rng.randint(1000, 900000)) / 100,
    }
    return labels, extra


def _draw(path: Path, layout: str, labels: dict, extra: dict) -> None:
    c = canvas.Canvas(str(path), pagesize=A4, invariant=1)
    width, height = A4
    european = layout == "compact"
    fmt = {"classic": "%d %B %Y", "compact": "%d.%m.%Y", "tricky": "%b %d, %Y"}[layout]
    sign = CURRENCIES[labels["currency"]]

    def line(x: float, y: float, s: str, size: int = 10, right: bool = False) -> None:
        c.setFont("Helvetica", size)
        (c.drawRightString if right else c.drawString)(x, height - y, s)

    names = {
        "classic": ("Invoice number", "Invoice date", "Due date", "Subtotal", "Tax", "Total"),
        "compact": ("Invoice no.", "Date", "Payable by", "Net", "VAT", "Amount due"),
        "tricky": ("Ref", "Issued", "Pay before", "Goods and services", "Sales tax", "Total"),
    }[layout]
    line(50, 60, labels["vendor_name"], 16)
    line(50, 80, "14 Mill Lane")
    line(50, 130, "Bill to:")
    line(50, 146, labels["buyer_name"])
    y = 60
    if layout == "tricky":  # Distractors: an order number and an older balance.
        line(545, y, f"Purchase order: {extra['order']}", right=True)
        y += 16
    line(545, y, f"{names[0]}: {labels['invoice_number']}", right=True)
    line(545, y + 16, f"{names[1]}: {extra['issued'].strftime(fmt)}", right=True)
    if extra["due"]:
        line(545, y + 32, f"{names[2]}: {extra['due'].strftime(fmt)}", right=True)

    y = 210
    for x, head in ((50, "Description"), (300, "Qty"), (380, "Unit price"), (490, "Amount")):
        line(x, y, head)
    for name, qty, price in extra["rows"]:
        y += 20
        line(50, y, name)
        line(300, y, str(qty))
        line(380, y, _amount(price, european))
        line(490, y, _amount(qty * price, european))
    y += 40
    for head, key in zip(names[3:], ("subtotal", "tax", "total"), strict=True):
        line(545, y, f"{head}: {sign}{_amount(Decimal(labels[key]), european)}", 11, right=True)
        y += 18
    if layout == "tricky":
        previous = _amount(extra["previous"], european)
        line(545, y + 10, f"Previous balance total: {sign}{previous}", right=True)
    c.save()


def generate(root: Path, count: int, seed: int = 7) -> None:
    root.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    with (root / "labels.jsonl").open("w", encoding="utf-8") as out:
        for i in range(count):
            layout = LAYOUTS[i % len(LAYOUTS)]
            labels, extra = _make(rng, layout)
            doc_id = f"gen-{i:05d}"
            _draw(root / f"{doc_id}.pdf", layout, labels, extra)
            row = {"id": doc_id, "file": f"{doc_id}.pdf", "group": layout, "labels": labels}
            out.write(json.dumps(row, sort_keys=True) + "\n")
