"""A copy of the review screen that needs no server, for GitHub Pages."""

import json
from importlib.resources import files
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from invoicebench import ocr, pages

SCRIPTS = '<script src="data.js"></script>\n<script src="demo.js"></script>\n<script>'


def web_files() -> dict[str, str]:
    source = files("invoiceflow")
    read = {name: source.joinpath(name).read_text(encoding="utf-8")
            for name in ("page.html", "review.html", "style.css", "demo.js", "reader.js")}
    return {
        "index.html": read["page.html"].replace("<script>", SCRIPTS, 1),
        "review.html": read["review.html"].replace("<script>", SCRIPTS, 1),
        "style.css": read["style.css"],
        "demo.js": read["demo.js"],
        "reader.js": read["reader.js"],
    }


def build(invoices: list[Path], out: Path) -> None:
    """Save the pages and their text. The browser finds the fields itself, as for an upload."""
    documents = []
    for path in invoices:
        document_id = str(uuid5(NAMESPACE_URL, path.name))
        images = pages.render(path)
        folder = out / "documents" / document_id / "pages"
        folder.mkdir(parents=True, exist_ok=True)
        for number, image in enumerate(images):
            image.convert("P", palette=1, colors=64).save(folder / f"{number}.png", optimize=True)
        pieces = [{"text": x.text, "page": x.page, "box": x.box} for x in ocr.read(images)]
        documents.append({
            "id": document_id, "filename": path.name, "pages": len(images), "pieces": pieces,
        })
    for name, text in web_files().items():
        (out / name).write_text(text, encoding="utf-8", newline="\n")
    data = json.dumps(documents, ensure_ascii=False)
    (out / "data.js").write_text(f"window.DEMO = {data};\n", encoding="utf-8", newline="\n")
