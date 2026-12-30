from pathlib import Path

from invoicebench.extract import RulesExtractor
from invoicebench.generate import generate
from invoiceflow import demo

PUBLISHED = Path(__file__).parent.parent / "demo"


def test_the_published_demo_matches_the_current_screen():
    for name, text in demo.web_files().items():
        assert (PUBLISHED / name).read_text(encoding="utf-8") == text, f"rebuild demo/{name}"


def test_build(tmp_path):
    generate(tmp_path / "gen", 1)
    demo.build([tmp_path / "gen" / "gen-00000.pdf"], RulesExtractor(), tmp_path / "out")
    assert len(list(tmp_path.glob("out/documents/*/pages/0.png"))) == 1
    assert "gen-00000.pdf" in (tmp_path / "out" / "data.js").read_text(encoding="utf-8")
