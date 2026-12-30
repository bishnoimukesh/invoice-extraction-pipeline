import pytest

from invoicebench import gate


def rows(wrong=(), count=10, model="open/m"):
    return {
        f"d{i}": {"model": model, "outcomes": {
            f: "wrong" if (i, f) in wrong else "correct" for f in ("tax", "total")}}
        for i in range(count)
    }


BASE = gate.snapshot(rows({(0, "tax")}))


@pytest.mark.parametrize("now,good", [
    (rows({(0, "tax")}), True),
    (rows(), True),
    (rows({(1, "tax")}), True),  # One broke and one was fixed.
    (rows({(0, "tax"), (1, "tax")}), False),
    (rows(count=9), False),  # A result that never arrived must not pass.
    (rows({(0, "tax")}, model="open/other"), False),
])
def test_gate(now, good):
    assert gate.compare(BASE, gate.snapshot(now))[0] is good


def test_mixed_models_are_refused():
    with pytest.raises(ValueError, match="one model"):
        gate.snapshot({**rows(count=1), "x": {"model": "other", "outcomes": {}}})


def test_fields_that_change_by_luck_are_not_compared():
    def run(total, tax):
        return {"model": "m", "outcomes": {"a": {"total": total, "tax": tax}}}

    baseline = gate.steady(run("correct", "correct"), run("wrong", "correct"))
    assert baseline["outcomes"]["a"] == {"total": "unsteady", "tax": "correct"}
    assert gate.compare(baseline, run("wrong", "correct"))[0]
    assert not gate.compare(baseline, run("correct", "wrong"))[0]
