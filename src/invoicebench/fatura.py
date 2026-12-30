"""Convert FATURA (https://zenodo.org/records/8261508, CC BY 4.0) to our dataset format.

A field is labelled only when FATURA labels it. FATURA leaves some printed fields unlabelled,
so a missing annotation never means "not on the invoice".
"""

import json
import random
import re
import shutil
from collections import defaultdict
from pathlib import Path

from .normalize import SYMBOLS, money, parse_date

# The dataset authors' own split by layout (Strat2_Split.txt), so the layouts we tune on never
# appear in the held-out set. They use the same ten layouts for "dev" and "test".
HELD_OUT = {50, 7, 32, 39, 2, 12, 4, 49, 10, 25}

NUMBER = re.compile(r"invoice\s*(?:number|id|#)\s*(\S+)", re.IGNORECASE)
AMOUNT = re.compile(r":\s*(\d+(?:\.\d+)?)\s*(USD|EUR|\$|€)?\s*$")
NAMES = {
    "issue_date": re.compile(r"(?:invoice )?date\s*:\s*(\S+)", re.IGNORECASE),
    "due_date": re.compile(r"due date\s*:\s*(\S+)", re.IGNORECASE),
    "buyer_name": re.compile(r"(?:bill to|buyer|bill_to)\s*:\s*(.+)", re.IGNORECASE),
}


def labels(annotation: dict) -> dict[str, str]:
    """Read our fields from one annotation. Anything unclear is left unlabelled."""
    texts = {
        key: value["text"].strip()
        for key, value in annotation.items()
        if isinstance(value, dict) and value.get("text")
    }
    out: dict[str, str] = {}
    if match := NUMBER.fullmatch(texts.get("NUMBER", "")):
        out["invoice_number"] = match.group(1)
    for field, key in (("issue_date", "DATE"), ("due_date", "DUE_DATE")):
        if match := NAMES[field].fullmatch(texts.get(key, "")):
            if day := parse_date(match.group(1)):
                out[field] = day.isoformat()
    if name := texts.get("SELLER_NAME"):
        out["vendor_name"] = " ".join(name.split())
    if match := NAMES["buyer_name"].match(texts.get("BUYER") or texts.get("BILL_TO", "")):
        out["buyer_name"] = match.group(1).strip()

    taxes = [key for key in texts if key == "TAX" or key.startswith("GST(")]
    sources = {"subtotal": "SUB_TOTAL", "total": "TOTAL"}
    if len(taxes) == 1:  # Some layouts print two tax lines; which one is "the" tax is unclear.
        sources["tax"] = taxes[0]
    signs = set()
    for field, key in sources.items():
        if match := AMOUNT.search(texts.get(key, "")):
            out[field] = str(money(match.group(1)))
            if match.group(2):
                signs.add(SYMBOLS.get(match.group(2), match.group(2)))
    if len(signs) == 1:
        out["currency"] = signs.pop()
    return out


def convert(source: Path, root: Path, held_out: bool, per_layout: int, seed: int = 7) -> int:
    """Copy a random sample with the same number of invoices for every layout."""
    layouts: dict[int, list[Path]] = defaultdict(list)
    for path in sorted((source / "Annotations" / "Original_Format").glob("*.json")):
        layout = int(re.match(r"Template(\d+)_", path.name).group(1))
        if (layout in HELD_OUT) == held_out:
            layouts[layout].append(path)
    if not layouts:
        raise ValueError(f"no FATURA annotations found in {source}")
    rng = random.Random(seed)
    chosen = [
        (layout, path)
        for layout, paths in sorted(layouts.items())
        for path in rng.sample(paths, min(per_layout, len(paths)))
    ]
    rng.shuffle(chosen)  # So that --limit still covers many layouts.
    root.mkdir(parents=True, exist_ok=True)
    with (root / "labels.jsonl").open("w", encoding="utf-8") as out:
        for layout, path in chosen:
            image = f"{path.stem}.jpg"
            shutil.copyfile(source / "images" / image, root / image)
            row = {
                "id": path.stem, "file": image, "group": f"template-{layout}",
                "labels": labels(json.loads(path.read_text(encoding="utf-8"))),
            }
            out.write(json.dumps(row, sort_keys=True) + "\n")
    return len(chosen)
