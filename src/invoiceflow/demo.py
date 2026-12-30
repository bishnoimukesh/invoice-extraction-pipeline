"""A copy of the review screen that needs no server, for GitHub Pages."""

import json
from importlib.resources import files
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from invoicebench import pages
from invoicebench.extract import Extractor

from .judge import Judge

SCRIPTS = '<script src="data.js"></script>\n<script src="demo.js"></script>\n<script>'


def web_files() -> dict[str, str]:
    source = files("invoiceflow")
    read = {name: source.joinpath(name).read_text(encoding="utf-8")
            for name in ("page.html", "review.html", "style.css", "demo.js")}
    return {
        "index.html": read["page.html"].replace("<script>", SCRIPTS, 1),
        "review.html": read["review.html"].replace("<script>", SCRIPTS, 1),
        "style.css": read["style.css"],
        "demo.js": read["demo.js"],
    }


def build(invoices: list[Path], extractor: Extractor, out: Path) -> None:
    judge = Judge(None, extractor.name)
    documents = []
    for path in invoices:
        result = extractor(path)
        if result.values is None:
            raise ValueError(f"{path.name}: {result.error}")
        verdict = judge(path, result, None)
        document_id = str(uuid5(NAMESPACE_URL, path.name))
        images = pages.render(path)
        folder = out / "documents" / document_id / "pages"
        folder.mkdir(parents=True, exist_ok=True)
        for number, image in enumerate(images):
            image.convert("P", palette=1, colors=64).save(folder / f"{number}.png", optimize=True)
        documents.append({
            "id": document_id, "filename": path.name, "state": "done", "last_error": None,
            "review": verdict.status, "reason": verdict.reason, "pages": len(images),
            "extraction": {"method": extractor.name, "fields": verdict.fields},
        })
    for name, text in web_files().items():
        (out / name).write_text(text, encoding="utf-8", newline="\n")
    data = json.dumps(documents, indent=1, ensure_ascii=False)
    (out / "data.js").write_text(f"window.DEMO = {data};\n", encoding="utf-8", newline="\n")
