# Invoice extraction pipeline

Reads invoices and returns structured data. The goal is to approve a field automatically only
when its measured chance of being correct is high enough, and to send the rest to a person.

**Status: step 2 of 6.** The benchmark and the job pipeline work. Confidence scoring and the
review screen are not built yet.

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

How it survives crashes:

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
