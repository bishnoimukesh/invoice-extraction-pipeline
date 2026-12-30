import json

import pytest
from PIL import Image

from invoicebench import dataset, fatura


def note(text):
    return {"bbox": [], "text": text}


def test_labels_are_read_and_unclear_ones_left_out():
    got = fatura.labels({
        "TABLE": [[]], "NUMBER": note("INVOICE ID INV/27-92/824"),
        "DATE": note("Invoice Date: 20-Apr-2010"), "DUE_DATE": note("Due Date : 25-Jul-2015"),
        "BUYER": note("Bill to:Ann Lee\n1 Road\nTown"),
        "SELLER_NAME": note("Berg, Ward and Wright"),
        "SUB_TOTAL": note("SUB_TOTAL : 826.86  EUR"), "TAX": note("TAX:VAT (3.23%):  26.72 EUR"),
        "TOTAL": note("BALANCE DUE : 828.69 EUR"),
    })
    assert got == {
        "invoice_number": "INV/27-92/824", "issue_date": "2010-04-20", "due_date": "2015-07-25",
        "buyer_name": "Ann Lee", "vendor_name": "Berg, Ward and Wright", "currency": "EUR",
        "subtotal": "826.86", "tax": "26.72", "total": "828.69",
    }
    # A due date filed under DATE, two taxes, and nothing else: no label is safe.
    assert fatura.labels({
        "DATE": note("Due Date : 25-Jul-2015"),
        "GST(9%)": note("GST(9%) : 12.80"), "GST(1%)": note("GST(1%) : 4.63"),
    }) == {}


@pytest.mark.parametrize("held_out", [True, False])
def test_split_keeps_layouts_apart(tmp_path, held_out):
    source = tmp_path / "src"
    (source / "Annotations" / "Original_Format").mkdir(parents=True)
    (source / "images").mkdir()
    for layout in (1, 2, 3, 50):
        for i in range(3):
            stem = f"Template{layout}_Instance{i}"
            path = source / "Annotations" / "Original_Format" / f"{stem}.json"
            path.write_text(json.dumps({"TOTAL": note("TOTAL : 5.00 $")}))
            Image.new("RGB", (9, 9)).save(source / "images" / f"{stem}.jpg")
    assert fatura.convert(source, tmp_path / "out", held_out, per_layout=2) == 4
    groups = {d.group for d in dataset.load(tmp_path / "out")}
    assert groups == ({"template-2", "template-50"} if held_out else {"template-1", "template-3"})
