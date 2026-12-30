import random

import pytest

from invoicebench import calibrate, cord, dataset, ocr, pages
from invoicebench.confidence import (
    ConfidenceModel,
    Example,
    calibration_error,
    choose_threshold,
    ranking,
    train,
)
from invoicebench.degrade import degrade
from invoicebench.evidence import candidates, contains, facts, locate, sums_agree
from invoicebench.generate import generate
from invoicebench.ocr import Line


def line(text, y, x=0.6):
    return Line(text, 0.99, 0, (x, y, x + 0.3, y + 0.02))


PAGE = [
    line("Blue Quarry Inc.", 0.05, 0.1), line("Issued: Jul 07, 2025", 0.10),
    line("Pay before: Aug 06, 2025", 0.12), line("Sales tax: $20.00", 0.5),
    line("Total: $120.00", 0.53), line("Previous balance total: $48.92", 0.56),
]


def check(field, value, quote=None, second=None, **others):
    return facts(field, {field: value, **others}, {field: quote}, PAGE, second)


def test_supported_and_unsupported_values_look_different():
    good = check("total", "120.00", "Total: $120.00", {"total": "120"})
    assert good["value_on_page"] == good["quote_gives_value"] == good["label_nearby"] == 1
    assert good["quote_on_page"] == 1 and good["second_read_agrees"] == 1
    assert good["single_candidate"] == pytest.approx(1 / 3)
    invented = check("total", "999.00", "Total: $999.00", {"total": "120"})
    assert invented["value_on_page"] == invented["second_read_agrees"] == 0


def test_a_missed_field_is_suspicious_when_its_label_is_printed():
    assert check("due_date", None)["label_nearby"] == 0
    assert check("invoice_number", None)["label_nearby"] == 1


def test_value_is_located_for_highlighting():
    assert locate("total", "120.00", "Total: $120.00", PAGE) is PAGE[4]
    assert locate("total", "999.00", "nothing like it", PAGE) is None


def test_candidates_skip_look_alikes():
    text = "INV/27-92/824 on 20-Apr-2010, 4.00 x 1,234.50, tel 079.086.0135"
    assert {str(v) for v in candidates("money", text)} == {"4.00", "1234.50"}
    assert len(candidates("date", text)) == 1


def test_whole_amounts_without_separators_are_found():
    assert contains("money", "91000", "TOTAL 91000") and contains("money", "91000", "91,000")
    assert not contains("money", "91000", "TOTAL 191000") and not candidates("money", "16424 Lane")


def test_receipt_labels_skip_unclear_amounts():
    truth = {"sub_total": {"subtotal_price": "60.000", "tax_price": ["1", "2"]},
             "total": {"total_price": "Rp 39.600"}}
    assert cord.labels(truth) == {"subtotal": "60000", "total": "39600"}
    assert cord.labels({"total": [{"total_price": "5"}]}) == {}


def test_sums():
    assert sums_agree({"subtotal": "100", "tax": "20.00", "total": "120.01"}) == 1
    assert sums_agree({"subtotal": "100", "tax": "20", "total": "130"}) == 0
    assert sums_agree({"subtotal": "100", "tax": None, "total": "130"}) == 0.5


def test_threshold_allows_for_luck():
    # Fifty out of fifty is not enough to claim 99%, but a thousand is.
    assert choose_threshold([(0.9, True)] * 50, 0.99) is None
    assert choose_threshold([(0.9, True)] * 1000 + [(0.2, False)] * 50, 0.99) == 0.9
    # Tied scores must be trusted together or not at all.
    assert choose_threshold([(0.9, True)] * 1000 + [(0.9, False)] * 50, 0.99) is None


def test_calibration_and_ranking():
    assert calibration_error([(0.75, True)] * 3 + [(0.75, False)]) == 0
    assert calibration_error([(0.95, False)] * 4) == pytest.approx(0.95)
    assert ranking([(0.9, True), (0.1, False)]) == 1 and ranking([(0.9, True)]) is None


def test_without_a_threshold_nothing_is_trusted(tmp_path):
    model = ConfidenceModel({}, 30.0)
    assert not model.trusts("total", {})
    model.threshold = 0.5
    model.save(tmp_path / "m.json")
    assert ConfidenceModel.load(tmp_path / "m.json").trusts("total", {})


def test_learning_finds_the_useful_fact():
    rng = random.Random(1)
    examples = []
    for i in range(4000):
        correct = rng.random() < 0.8
        agrees = float(correct if rng.random() < 0.97 else not correct)
        found = {"second_read_agrees": agrees, "clear_print": rng.random()}
        examples.append(Example(str(i), f"g{i % 10}", "total", found, correct))
    model = calibrate.fit(examples, 0.98)
    result = calibrate.evaluate(model, examples)
    assert result["approved_accuracy"] >= 0.98 and result["calibration_error"] < 0.03
    sure = {"second_read_agrees": 1.0, "clear_print": 1.0}
    assert model.trusts("total", sure) and not model.trusts("tax", sure)  # Never seen in training.
    assert calibrate.fit(examples, 0.98, ("second_read_agrees",)).threshold is None
    with pytest.raises(ValueError, match="both"):
        train([e for e in examples if e.correct])


def test_ocr_reads_clean_and_degraded_pages(tmp_path):
    generate(tmp_path / "a", 2)
    assert degrade(tmp_path / "a", tmp_path / "b") == 2
    for folder in ("a", "b"):
        for doc in dataset.load(tmp_path / folder):
            lines = ocr.read(pages.render(doc.path))
            found = locate("vendor_name", doc.labels["vendor_name"], None, lines)
            assert found and found.box[1] < 0.15
            assert all(0 <= v <= 1.01 for v in found.box)


def test_folds_keep_layouts_apart_and_use_every_example_once():
    examples = [Example(str(i), f"g{i % 7}", "total", {}, True) for i in range(40)]
    parts = calibrate.folds(examples)
    assert sorted(e.document for _, held in parts for e in held) == sorted(map(str, range(40)))
    assert all(not {e.group for e in a} & {e.group for e in b} for a, b in parts)


def test_curve_treats_equal_scores_as_one_step():
    assert calibrate.curve([(0.9, True), (0.5, True), (0.5, False)]) == [(1 / 3, 1.0), (1.0, 2 / 3)]


def test_an_amount_beside_a_service_charge_is_not_trusted_as_tax():
    lines = [
        line("Service", 0.50, 0.1), line("21,000", 0.50, 0.7),
        line("Tax", 0.54, 0.1), line("30,000", 0.54, 0.7),
    ]
    assert facts("tax", {"tax": "21,000"}, {}, lines)["no_other_label"] == 0.0
    assert facts("tax", {"tax": "30,000"}, {}, lines)["no_other_label"] == 1.0
