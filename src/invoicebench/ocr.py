"""Independent reading of the page, used to check the model and to locate each value."""

import threading
from dataclasses import asdict, dataclass
from functools import cache

from PIL import Image


@dataclass(frozen=True)
class Line:
    text: str
    score: float
    page: int
    box: tuple[float, float, float, float]  # Left, top, right, bottom as fractions of the page.

    def as_dict(self) -> dict:
        return asdict(self)


@cache
def _engine():
    from rapidocr import RapidOCR  # Slow to import, and not needed by every command.

    return RapidOCR(params={"Global.log_level": "error"}), threading.Lock()


def read(images: list[Image.Image]) -> list[Line]:
    import numpy as np

    engine, lock = _engine()
    lines = []
    for number, image in enumerate(images):
        with lock:
            found = engine(np.asarray(image.convert("RGB"))[:, :, ::-1])
        if found.boxes is None:
            continue
        for corners, text, score in zip(found.boxes, found.txts, found.scores, strict=True):
            xs, ys = corners[:, 0] / image.width, corners[:, 1] / image.height
            box = tuple(round(float(v), 4) for v in (xs.min(), ys.min(), xs.max(), ys.max()))
            lines.append(Line(text, float(score), number, box))
    return lines
