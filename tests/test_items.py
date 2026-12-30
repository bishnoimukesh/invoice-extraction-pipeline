import json

from invoicebench import cord, items
from invoicebench.extract import OpenModelExtractor
from invoicebench.generate import generate


def item(description, amount, quantity=None):
    return {"description": description, "quantity": quantity, "unit_price": None, "amount": amount}


def test_rows_match_once_in_any_order():
    labels = [item("Ice Tea", "18000", "1 x"), item("Ice Tea", "18000", "1 x"), item("Rice", "5")]
    assert items.matched(labels, [item("rice", "5.00"), item("ICE TEA", "18,000", "1")]) == 2
    assert items.matched(labels[:1], [item("Ice Tea", "18000", "2")]) == 0
    assert items.matched(labels[:1], [item("Ice Tea", "19000", "1")]) == 0


def test_quantities():
    assert [items.quantity(q) for q in ("2", "2 x", "x2", "2.00", "2 pcs", None, "two", "10")] == [
        "2", "2", "2", "2", "2", None, None, "10",
    ]


def test_receipts_with_unclear_rows_have_no_item_labels():
    row = {"nm": "Tea", "cnt": "1 x", "price": "18,000"}
    assert cord.items({"menu": row}) == [
        {"description": "Tea", "amount": "18000", "quantity": "1 x"}
    ]
    assert cord.items({"menu": [row, {"nm": "Free"}]}) is None and cord.items({}) is None


def test_reading_items(tmp_path, monkeypatch):
    generate(tmp_path, 1)
    extractor = OpenModelExtractor("m")
    answer = {"items": [item("Tea", "18000", "1")]}
    sent = {}

    def ask(body):
        sent.update(body)
        return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(answer)}}]}

    monkeypatch.setattr(extractor, "_ask", ask)
    rows, error, _ = extractor.items(tmp_path / "gen-00000.pdf")
    assert rows == answer["items"] and error is None
    assert "item table" in sent["messages"][0]["content"]
    answer["items"][0]["amount"] = 5
    assert extractor.items(tmp_path / "gen-00000.pdf")[1] == "reply did not match the schema"


def test_report_counts_extra_rows_against_the_document():
    label = [item("Tea", "1")]
    rows = [
        {"item_labels": label, "items": label, "error": None},
        {"item_labels": label, "items": [*label, item("Total", "1")], "error": None},
        {"item_labels": label, "items": None, "error": "stopped"},
    ]
    line = items.report({"m": rows}).splitlines()[-1]
    assert "| m | 3 | 66.7% | 66.7% | 33.3% (" in line and line.endswith("| 1 |")
