import json
import shutil
import subprocess
from pathlib import Path

import pytest

from invoicebench import ocr, pages
from invoicebench.generate import generate
from invoicebench.items import adds_up
from invoicebench.normalize import canonical
from invoicebench.schema import FIELD_KINDS
from invoiceflow import demo

PUBLISHED = Path(__file__).parent.parent / "demo"


def test_the_published_demo_matches_the_current_screen():
    for name, text in demo.web_files().items():
        assert (PUBLISHED / name).read_text(encoding="utf-8") == text, f"rebuild demo/{name}"


def test_build(tmp_path):
    generate(tmp_path / "gen", 1)
    demo.build([tmp_path / "gen" / "gen-00000.pdf"], tmp_path / "out")
    assert len(list(tmp_path.glob("out/documents/*/pages/0.png"))) == 1
    assert "gen-00000.pdf" in (tmp_path / "out" / "data.js").read_text(encoding="utf-8")


CHECK = """
import { readFileSync } from "node:fs";
const { pickFields, pickItems, clean } = await import(process.argv[1]);
const rows = JSON.parse(readFileSync(0, "utf8"));
const read = process.argv[2] === "items" ? pieces => pickItems(pieces).rows : pieces =>
  clean(Object.fromEntries(
    Object.entries(pickFields(pieces)).map(([k, f]) => [k, f.value]))).values;
console.log(JSON.stringify(rows.map(read)));
"""


def in_node(tmp_path, pieces, *args):
    reader = tmp_path / "reader.mjs"
    reader.write_text(demo.web_files()["reader.js"], encoding="utf-8")
    found = subprocess.run(
        ["node", "--input-type=module", "-e", CHECK, reader.as_uri(), *args],
        input=json.dumps(pieces), capture_output=True, text=True, encoding="utf-8", check=True,
    )
    return json.loads(found.stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")
def test_the_browser_reader_finds_every_field_on_all_layouts(tmp_path):
    root = tmp_path / "gen"
    generate(root, 6)
    rows = [json.loads(line) for line in (root / "labels.jsonl").open(encoding="utf-8")]
    pieces = [
        [{"text": x.text, "page": x.page, "box": x.box} for x in ocr.read(pages.render(path))]
        for path in (root / row["file"] for row in rows)
    ]
    for row, items in zip(rows, in_node(tmp_path, pieces, "items"), strict=True):
        assert items and adds_up(items, row["labels"]), row["id"]
    for row, values in zip(rows, in_node(tmp_path, pieces), strict=True):
        for name, kind in FIELD_KINDS.items():
            expected = canonical(kind, row["labels"][name])
            assert canonical(kind, values[name]) == expected, (row["id"], name)
