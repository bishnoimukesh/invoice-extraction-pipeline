# Invoice extraction pipeline

Reads invoices and returns structured data. The goal is to approve a field automatically only
when its measured chance of being correct is high enough, and to send the rest to a person.

**Status: in progress.** The benchmark, the job pipeline and the review screen work. Confidence
scoring is built but not trained yet, so for now a person checks every invoice.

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

| Method | Data | Fields correct | Invoices fully correct |
| --- | --- | --- | --- |
| Regular expressions | 150 generated invoices | 87.4% | 66.7% |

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
be downloaded as CSV or JSON.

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

## Design choices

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
