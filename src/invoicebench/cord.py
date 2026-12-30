"""Convert CORD receipts (https://huggingface.co/datasets/naver-clova-ix/cord-v2, CC BY 4.0).

These are photos of real receipts. Names and dates are blurred in the source, so only the
amounts are labelled. Receipts have no known layouts, so each one is its own group.
"""

import io
import json
import random
from pathlib import Path

from PIL import Image

from .normalize import money

SOURCES = {
    "subtotal": ("sub_total", "subtotal_price"),
    "tax": ("sub_total", "tax_price"),
    "total": ("total", "total_price"),
}


def labels(ground_truth: dict) -> dict[str, str]:
    """Read the amounts. A list means several were printed, so none is safe to use."""
    out = {}
    for field, (section, key) in SOURCES.items():
        block = ground_truth.get(section)
        text = block.get(key) if isinstance(block, dict) else None
        if isinstance(text, str) and (value := money(text.removeprefix("Rp").strip(" ."))):
            out[field] = str(value)
    return out


def convert(files: list[Path], root: Path, count: int, seed: int = 7) -> int:
    import pyarrow.parquet as pq

    rows = []
    for path in sorted(files):
        texts = pq.read_table(path, columns=["ground_truth"]).column(0).to_pylist()
        for i, text in enumerate(texts):
            if found := labels(json.loads(text)["gt_parse"]):
                rows.append((path, i, found))
    chosen = random.Random(seed).sample(rows, min(count, len(rows)))
    root.mkdir(parents=True, exist_ok=True)
    images = {}
    for path in {c[0] for c in chosen}:
        images[path] = pq.read_table(path, columns=["image"]).column(0)
    with (root / "labels.jsonl").open("w", encoding="utf-8") as out:
        for path, i, found in chosen:
            name = f"cord-{path.stem.split('-of-')[0]}-{i:04d}"
            data = images[path][i].as_py()["bytes"]
            Image.open(io.BytesIO(data)).convert("RGB").save(root / f"{name}.jpg", quality=92)
            row = {"id": name, "file": f"{name}.jpg", "group": name, "labels": found}
            out.write(json.dumps(row, sort_keys=True) + "\n")
    return len(chosen)
