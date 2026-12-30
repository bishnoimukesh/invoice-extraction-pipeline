"""Make clean invoices look like poor scans: low resolution, blur, tilt, grey paper and noise.

This is a simulation. It gives the models something to get wrong, but it is not a substitute for
real scans, and results on it must say so.
"""

import json
import random
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter

from . import dataset, pages


def scan(image: Image.Image, rng: random.Random) -> Image.Image:
    width, height = image.size
    small = rng.uniform(0.62, 0.95)
    image = image.convert("L").resize(
        (int(width * small), int(height * small)), Image.Resampling.BILINEAR
    )
    image = image.rotate(rng.uniform(-1.5, 1.5), Image.Resampling.BILINEAR, fillcolor=255)
    image = image.filter(ImageFilter.GaussianBlur(rng.uniform(0.0, 0.7)))
    paper, ink = rng.randint(205, 250), rng.randint(20, 110)
    image = image.point(lambda v: ink + v * (paper - ink) // 255)
    grain = Image.frombytes("L", image.size, rng.randbytes(image.width * image.height))
    strength = rng.uniform(0.02, 0.14)
    grain = grain.point(lambda v: int(128 + (v - 128) * strength))
    return ImageChops.add(image, grain, scale=1, offset=-128)


def degrade(source: Path, root: Path, seed: int = 7) -> int:
    root.mkdir(parents=True, exist_ok=True)
    docs = dataset.load(source)
    with (root / "labels.jsonl").open("w", encoding="utf-8") as out:
        for d in docs:
            images = pages.render(d.path)
            if len(images) != 1:
                raise ValueError(f"{d.id}: only one-page invoices are supported")
            rng = random.Random(f"{seed}:{d.id}")
            scan(images[0], rng).save(root / f"{d.id}.jpg", quality=rng.randint(35, 80))
            row = {"id": d.id, "file": f"{d.id}.jpg", "group": d.group, "labels": d.labels}
            out.write(json.dumps(row, sort_keys=True) + "\n")
    return len(docs)
