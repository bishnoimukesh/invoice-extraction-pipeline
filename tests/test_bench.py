import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from types import SimpleNamespace as NS

import pytest
from PIL import Image

from invoicebench import dataset, pages
from invoicebench.cli import main
from invoicebench.extract import ClaudeExtractor, Extraction, RulesExtractor
from invoicebench.generate import generate
from invoicebench.normalize import money, parse_date
from invoicebench.run import Budget, run
from invoicebench.schema import FIELD_KINDS
from invoicebench.score import outcome, summarise, wilson


@pytest.fixture
def docs(tmp_path):
    generate(tmp_path / "data", 9)
    return dataset.load(tmp_path / "data")


@pytest.mark.parametrize("raw,want", [
    ("$1,234.50", "1234.50"), ("1.234,50 €", "1234.50"), ("1 234,50", "1234.50"),
    ("1,234", "1234"), ("1,234,567", "1234567"), ("(12.00)", "-12"), ("0.05", "0.05"),
    ("USD 1,234.50", "1234.50"), ("-€5.00", "-5"),
    ("n/a", None), ("12.00 and 13.00.", None),
])
def test_money(raw, want):
    assert money(raw) == (Decimal(want) if want else None)


def test_dates_refuse_to_guess():
    assert parse_date("5 March 2024") == parse_date("05.03.2024") == date(2024, 3, 5)
    assert parse_date("25/03/2024") == parse_date("03/25/2024") == date(2024, 3, 25)
    assert parse_date("03/04/2024") is None


@pytest.mark.parametrize("field,label,value,want", [
    ("total", "100.00", "100", "correct"), ("total", "100.00", "10", "wrong"),
    ("due_date", None, None, "correct_absent"), ("due_date", None, "2024-01-01", "invented"),
    ("due_date", "2024-01-01", None, "missed"), ("currency", "USD", "$", "correct"),
    ("vendor_name", "Blue Quarry Inc.", "BLUE QUARRY INC", "correct"),
])
def test_outcomes(field, label, value, want):
    assert outcome(field, label, value) == want


def test_wilson_is_not_overconfident():
    low, high = wilson(20, 20)
    assert low == pytest.approx(0.839, abs=0.001) and high == pytest.approx(1)


def test_generated_totals_add_up_and_repeat(docs, tmp_path):
    for d in docs:
        subtotal, tax, total = (Decimal(d.labels[f]) for f in ("subtotal", "tax", "total"))
        assert subtotal + tax == total
    generate(tmp_path / "again", 9)
    for d in docs:
        assert d.path.read_bytes() == (tmp_path / "again" / d.path.name).read_bytes()


def test_images_fit_model_limits():
    for size in ((3000, 4000), (9000, 500), (800, 600)):
        fitted = pages.fit(Image.new("RGB", size))
        assert max(fitted.size) <= pages.MAX_EDGE
        assert pages.image_tokens(*fitted.size) <= pages.MAX_TOKENS
    assert fitted.size == (800, 600)


class FakeClient:
    def __init__(self, text, stop="end_turn"):
        self.messages, self.reply, self.calls = self, (text, stop), []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return NS(content=[NS(type="text", text=self.reply[0])], stop_reason=self.reply[1],
                  usage=NS(input_tokens=1000, output_tokens=100))


def test_claude_reply_is_parsed_and_labels_are_not_sent(docs):
    reply = {f: {"value": docs[0].labels[f], "quote": "q"} for f in FIELD_KINDS}
    client = FakeClient(json.dumps(reply))
    result = ClaudeExtractor("claude-haiku-5-5", client)(docs[0].path)
    assert result.values == docs[0].labels
    assert result.cost_usd == pytest.approx(0.00015)
    sent = json.dumps(client.calls[0]["messages"][0]["content"][1:]) + client.calls[0]["system"]
    assert docs[0].labels["invoice_number"] not in sent


@pytest.mark.parametrize("text,stop", [
    ("{", "end_turn"), ("", "end_turn"), ("{}", "refusal"), ("{}", "schema_enforcement_failed"),
])
def test_bad_replies_fail_but_still_cost(docs, text, stop):
    result = ClaudeExtractor("claude-haiku-5-5", FakeClient(text, stop))(docs[0].path)
    assert result.values is None and result.error and result.cost_usd > 0


class Stub:
    name = "stub"

    def __init__(self, cost=0.0, broken=False):
        self.cost, self.broken, self.seen = cost, broken, 0

    def max_cost(self, path):
        return self.cost

    def __call__(self, path):
        self.seen += 1
        if self.broken:
            raise ValueError("unreadable")
        return Extraction(values={}, cost_usd=self.cost)


def test_budget_is_never_exceeded(docs, tmp_path):
    budget, stub = Budget(0.35), Stub(cost=0.1)
    rows, skipped = run(stub, docs, tmp_path / "r.jsonl", budget, workers=8)
    assert budget.spent <= 0.35 and len(rows) + skipped == len(docs) and stub.seen == len(rows)


def test_results_resume_without_paying_twice(docs, tmp_path):
    run(Stub(), docs[:4], tmp_path / "r.jsonl", Budget(1))
    second = Stub()
    rows, _ = run(second, docs, tmp_path / "r.jsonl", Budget(1))
    assert second.seen == 5 and len(rows) == 9


def test_failed_documents_count_as_wrong(docs, tmp_path):
    rows, _ = run(Stub(broken=True), docs, tmp_path / "r.jsonl", Budget(1))
    summary = summarise(rows)
    assert summary["failed_documents"] == 9 and summary["field_accuracy"] == 0


def test_rules_read_the_easy_layout_but_not_the_tricky_one(docs):
    easy = next(d for d in docs if d.group == "classic")
    hard = next(d for d in docs if d.group == "tricky")
    results = [RulesExtractor()(d.path).values for d in (easy, hard)]
    assert all(outcome(f, easy.labels[f], results[0][f]) == "correct" for f in FIELD_KINDS)
    assert outcome("invoice_number", hard.labels["invoice_number"], results[1]["invoice_number"]) \
        != "correct"


def test_parallel_pdf_reads_are_safe(tmp_path):
    generate(tmp_path / "d", 40)
    many = dataset.load(tmp_path / "d")
    rows, _ = run(RulesExtractor(), many, tmp_path / "r.jsonl", Budget(0), workers=8)
    assert len(rows) == 40 and not any(row["error"] for row in rows)
    with ThreadPoolExecutor(8) as pool:
        assert all(len(images) == 1 for images in pool.map(pages.render, [d.path for d in many]))


def test_command_prints_a_report(tmp_path, capsys):
    data = str(tmp_path / "d")
    assert main(["generate", data, "--count", "3"]) == 0
    assert main(["run", data, "--out", str(tmp_path / "o")]) == 0
    assert "| rules | 3 |" in capsys.readouterr().out
