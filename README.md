# Invoice extraction pipeline

Reads invoices and returns structured data. The goal is to approve a field automatically only
when its measured chance of being correct is high enough, and to send the rest to a person.

**Main result: on real receipts it had never seen, the system approved 73% of the amounts by itself,
and 99.0% of those were right** (298 amounts, 95% interval 97.1% to 99.7%). The models are free and
open. [How this was measured](#confidence-results)

![Accuracy of approved fields against the share approved](docs/confidence.svg)

**[Try the review screen](https://bishnoimukesh.github.io/invoice-extraction-pipeline/demo/)** in
your browser, with made-up invoices or your own. Files you add never leave your computer. The demo
reads them with simple rules, not with the AI model, and reads clean invoices far better than poor
scans.

## Benchmark

Needs Python 3.11 or later and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run invoicebench generate data/generated --count 150
uv run invoicebench run data/generated            # free baseline, no API key
export ANTHROPIC_API_KEY=...                      # then compare Claude models
uv run invoicebench run data/generated --max-cost 1 --out runs/claude \
  --models rules claude-haiku-5-5 claude-sonnet-5-6 claude-opus-5-6
```

On Windows, in PowerShell:

```powershell
uv sync
uv run invoicebench generate data/generated --count 150
uv run invoicebench run data/generated
$env:ANTHROPIC_API_KEY = "..."
uv run invoicebench run data/generated --max-cost 1 --out runs/claude `
  --models rules claude-haiku-5-5 claude-sonnet-5-6 claude-opus-5-6
```

### Free open models

`open/<model>` uses any server that speaks the OpenAI chat format. By default that is
[Ollama](https://ollama.com) on the same computer; set `OPEN_MODEL_URL` and, if needed,
`OPEN_MODEL_KEY` to use another. The pipeline accepts the same names through `EXTRACTOR`.

Nothing has to be installed to measure them: the
[benchmark workflow](.github/workflows/benchmark.yml) runs the models on GitHub's own machines,
without any key. Start it from the Actions tab.

### Public invoices

[FATURA](https://zenodo.org/records/8261508) has 10,000 generated invoices in 50 layouts
(CC BY 4.0, described in [this paper](https://arxiv.org/abs/2311.11856)). Download and unzip it, then:

```bash
uv run invoicebench import-fatura path/to/invoices_dataset_final data/fatura-dev
uv run invoicebench import-fatura path/to/invoices_dataset_final data/fatura-heldout --held-out
```

The two import commands are the same in PowerShell.

Tune only on the 40 development layouts. The other ten are kept for final tests.

Two limits to know about:

- The amounts are random. Of 3,798 invoices with a subtotal, one kind of tax and a total, only 5
  add up, so FATURA cannot be used to judge arithmetic checks.
- Some printed fields have no label. Those are left out of the score, not counted as absent.

### Public receipts

[CORD](https://huggingface.co/datasets/naver-clova-ix/cord-v2) has photos of real receipts
(CC BY 4.0). Only the subtotal, tax and total are used, because the other fields are not labelled.

```bash
uv sync --extra cord
uv run --extra cord invoicebench import-cord data/cord-test path/to/test-*.parquet
```

`invoicebench degrade` makes clean invoices look like poor scans. Results on those are always
named as simulated.

## Confidence

A model's own certainty is not trusted. For each value, the pipeline collects evidence that does
not depend on the model that read it: whether separate text recognition finds the value on the
page, whether a second model gives the same answer, and whether the amounts add up. A small
logistic regression turns that evidence into the chance that the value is correct.

```bash
uv run invoicebench evidence DATA RESULTS --model MODEL --second SECOND --out dev.jsonl
uv run invoicebench calibrate dev.jsonl test.jsonl --target 0.99 --out confidence.json \
  --extractor open/MODEL --second open/SECOND
```

The approval threshold is chosen on development documents and tested on others.

To use the result, set `EXTRACTOR`, `SECOND_EXTRACTOR` and `CONFIDENCE_MODEL`. A confidence model
is ignored if it was made for other extractors. An invoice skips review only when every field is
above the threshold, and 5% of those are still sent to a person, so confident mistakes are found.

## Results so far

### Confidence results

Qwen3-VL 4B reads the receipt and Qwen3-VL 2B reads it again. The confidence model was trained on 199
CORD receipts. Its evidence and threshold were fixed before any result on the 196 test receipts was seen.

| Test on unseen receipts | Amounts approved | Accuracy of approved (95% interval) | Receipts with no review |
| --- | --- | --- | --- |
| Approve everything | 100% | 89.7% | 100% |
| Only when the second read agrees | 64.2% | 98.9% (96.7% to 99.6%) | 39.3% |
| **All evidence** | **73.0%** | **99.0% (97.1% to 99.7%)** | **59.2%** |
| All evidence, without possible repeats | 71.2% | 99.0% (96.6% to 99.7%) | 58.2% |

What to keep in mind:

- The threshold was chosen to be 95% certain of at least 95% accuracy. The test gave 99.0%, but 298
  approved amounts are too few to promise 99%.
- Only the subtotal, tax and total are covered, because CORD labels no other header field. The
  confidence model never approves a field it was not trained on, so invoices still go to a person.
- CORD has near copies of some receipts on both sides of its own split. The last row leaves out
  all 55 test receipts that might be repeats.
- The second read gives most of the benefit. Without it, nothing could be approved. The other
  evidence mainly raises the number of receipts that need no review.
- Scores are close to true chances: the calibration error is 0.039.

### Reading results

| Method | Data | Fields correct | Invoices fully correct |
| --- | --- | --- | --- |
| Qwen3-VL 4B | 196 real receipts (CORD, amounts only) | 89.7% | 80.6% |
| Qwen3-VL 2B | 196 real receipts (CORD, amounts only) | 82.8% | 73.5% |
| Qwen3-VL 2B | 200 generated invoices, ten unseen layouts (FATURA) | 99.2% | 93.5% |
| Qwen3-VL 4B | 200 generated invoices, ten unseen layouts (FATURA) | 99.0% | 92.5% |
| Qwen3-VL 4B | 40 generated invoices (FATURA) | about 98% | 90.0% |
| Qwen3-VL 2B | 40 generated invoices (FATURA) | about 97% | 85.0% |
| Qwen3.5 4B | 40 generated invoices (FATURA) | about 97% | 82.5% |
| Regular expressions | 150 generated invoices | 87.4% | 66.7% |

The ten unseen layouts were read once, at the end. The buyer's name was the weakest field, at about
96%. On these clean pages the smaller model is as good as the larger one; on photos of receipts it is not.

On a free GitHub machine without a graphics card, half of the receipts took under 58 seconds with
the 2B model and under 95 seconds with the 4B model.

Generated invoices are clean and have only three layouts. The rules were written alongside them,
so this checks that the benchmark works; it is not evidence about real invoices. The rules fail
on the third layout, which uses unfamiliar labels.

## Pipeline

With [Docker](https://docs.docker.com/get-started/get-docker/):

```bash
docker compose up --build
```

Open http://127.0.0.1:8000 and upload invoices. API documentation is at `/docs`. There is no login
yet, so it listens on this computer only. By default it uses the free rules, which read only PDFs
that contain text.

To use free models from [Ollama](https://ollama.com) on the same computer, put this in a file named
`.env` next to `compose.yaml`, then start it again:

```bash
EXTRACTOR=open/qwen3-vl:4b-instruct
SECOND_EXTRACTOR=open/qwen3-vl:2b-instruct
CONFIDENCE_MODEL=models/cord-confidence.json
LINE_ITEMS=1
```

### Line items

With `LINE_ITEMS=1` the model reads the item table in a second request, so a long table cannot spoil
the other fields. A person always checks the rows, so no invoice skips review while line items are on.

On 98 development receipts, Qwen3-VL 4B found 88.3% of the rows and read 70.4% of the tables right in
every detail (95% interval 60.7% to 78.5%). Trusting tables that add up to the printed subtotal was
tried and rejected: 81 did, but only 61 of those were right in every detail (75%, interval 65% to
83%). Wrong names and quantities, and extra rows without a price, do not change the sum.

A second read by Qwen3-VL 2B helps more. The two models gave the same table for 62 receipts. All 62 had
the right amounts, but only 56 were right in every detail (90%, interval 80% to 96%). That is still too
few to skip review.

On 96 test receipts read once at the end, the 4B model found 88.2% of the rows and read 66.7% of the
tables right in every detail (interval 56.8% to 75.3%).

The review screen still shows whether the rows add up while they are edited. Rows can be corrected, added
and removed.

### Review

Moving between values marks where each one was read on the page. Doubtful values must be confirmed
one at a time before the invoice can be saved.

| Key | Action |
| --- | --- |
| Enter | Confirm the value and go to the next doubtful one |
| Esc | Restore the value |
| Ctrl+Enter | Save and open the next invoice |
| Alt+K | Skip |

Every review is kept beside the machine's own result, which is never changed. If two people open
the same invoice, the second one to save is told, and nothing is overwritten. Finished invoices can
be downloaded as CSV or JSON. Line items have a CSV file of their own.

The public demo in [`demo/`](demo) is the same screen without a server. It uses [PDF.js](https://mozilla.github.io/pdf.js/) 6.5.438
and [Tesseract.js](https://github.com/naptha/tesseract.js) 7.0.0, both Apache 2.0, from `demo/lib`. After
changing the screen, rebuild it from generated invoices only:

```bash
uv run invoiceflow demo data/generated/gen-0000[0-5].pdf --out demo
```

### Surviving crashes


- A document and its job are saved in one transaction, after the file is safely on disk.
- A worker holds a job through a lease that it keeps renewing. If the worker dies, the lease runs
  out and another worker takes over.
- Each claim gets a new token, and only the current token can save a result. The model may be
  called twice after a crash, but one result is saved.
- An invoice that stops every worker is given up after four attempts.
- Every attempt is kept with its outcome and cost.

[One test](tests/test_flow.py) kills real worker processes five times while they are working and
checks that all 24 documents finish with exactly one result each.

## Learning from corrections

`invoiceflow labels FOLDER` saves reviews as labelled data for the benchmark. It skips values that
were trusted and left alone, because nobody confirmed them.

The [accuracy check](.github/workflows/accuracy.yml) reads 32 invoices with a free model on every
pull request that changes the extraction. It fails when more fields break than are fixed. An
unchanged version [passed](https://github.com/bishnoimukesh/invoice-extraction-pipeline/actions/runs/52840532233),
and a deliberately broken prompt
[was stopped](https://github.com/bishnoimukesh/invoice-extraction-pipeline/actions/runs/52843451658).
The baseline comes from two identical runs, and the 3 of 288 fields that differed between them are
not compared. It allows a net loss of 8 fields, so it catches clear damage, not small losses.

## Design choices

The reasons behind the main decisions, and what was tried and rejected, are in the
[design notes](docs/design.md).

- **Failures count as errors.** An unreadable invoice is wrong on every labelled field.
- **Ambiguous dates are not guessed.** 03/04/2024 never silently matches either reading.
- **Cost is capped before each call.** The highest possible cost of a call is reserved first, so
  parallel calls stay under the limit. An automatic retry after a dropped connection may still be
  billed without being counted, so also set a spending limit in the Claude Console.
- **Runs resume.** Each result is saved as it arrives and is not paid for twice. Use a new
  `--out` folder after changing the prompt or the data.
- **Invoices are untrusted.** The model has no tools, so hidden instructions can at worst cause a
  wrong field.
- **No fallback model.** A refused request counts as a failure, so results never mix two models.

## Development

```bash
uv run ruff check .
uv run pytest
```

The database tests are skipped unless `TEST_DATABASE_URL` points to an empty Postgres database
whose name ends in `_test`. Its tables are dropped.
