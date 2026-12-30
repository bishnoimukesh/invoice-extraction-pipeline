"""Turn a PDF or image into page images we control, already sized for the model.

Sending our own images, instead of the PDF, means pixel positions can be mapped back later.
"""

import base64
import io
import math
import threading
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image

PATCH, MAX_EDGE, MAX_TOKENS = 28, 2576, 4784  # Vision limits for Claude 4.7 and later.
MAX_PAGES = 5
PDFIUM = threading.Lock()  # PDFium is not thread-safe; parallel use crashes the process.


def image_tokens(width: int, height: int) -> int:
    return math.ceil(width / PATCH) * math.ceil(height / PATCH)


def _fits(width: int, height: int) -> bool:
    return max(width, height) <= MAX_EDGE and image_tokens(width, height) <= MAX_TOKENS


def fit(image: Image.Image) -> Image.Image:
    """Shrink, never enlarge, so the API does not resize the image itself."""
    width, height = image.size
    scale = 1.0
    while not _fits(max(1, int(width * scale)), max(1, int(height * scale))):
        scale *= 0.99
    if scale == 1.0:
        return image
    size = (max(1, int(width * scale)), max(1, int(height * scale)))
    return image.resize(size, Image.Resampling.LANCZOS)


def render(path: Path, dpi: int = 150) -> list[Image.Image]:
    if path.suffix.lower() != ".pdf":
        with Image.open(path) as image:
            return [fit(image.convert("RGB"))]
    with PDFIUM, pdfium.PdfDocument(path) as pdf:
        if len(pdf) > MAX_PAGES:  # Never drop pages silently.
            raise ValueError(f"{path.name} has {len(pdf)} pages; the limit is {MAX_PAGES}")
        images = []
        for page in pdf:
            images.append(page.render(scale=dpi / 72).to_pil().convert("RGB"))
            page.close()
    return [fit(image) for image in images]


def pdf_text(path: Path) -> str:
    parts = []
    with PDFIUM, pdfium.PdfDocument(path) as pdf:
        for page in pdf:
            text = page.get_textpage()
            parts.append(text.get_text_range())
            text.close()
            page.close()
    return "\n".join(parts)


def to_block(image: Image.Image) -> dict:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    data = base64.standard_b64encode(buffer.getvalue()).decode()
    return {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": data}}
