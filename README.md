# Invoice extraction pipeline

Reads invoices and returns structured data. The goal is to approve a field automatically only
when its measured chance of being correct is high enough, and to send the rest to a person.

**Status: step 1 of 6.** The accuracy and cost benchmark works. The job pipeline, confidence
scoring and review screen are not built yet. No Claude results have been measured yet.

## Try it

Needs Python 3.11 or later and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run invoicebench generate data/generated --count 150
uv run invoicebench run data/generated            # free baseline, no API key
export ANTHROPIC_API_KEY=...                      # then compare Claude models
uv run invoicebench run data/generated --max-cost 1 --out runs/claude \
  --models rules claude-haiku-5-5 claude-sonnet-5-6 claude-opus-5-6
```

## Results so far

| Method | Data | Fields correct | Invoices fully correct |
| --- | --- | --- | --- |
| Regular expressions | 150 generated invoices | 87.4% | 66.7% |

Generated invoices are clean and have only three layouts. The rules were written alongside them,
so this checks that the benchmark works; it is not evidence about real invoices. The rules fail
on the third layout, which uses unfamiliar labels.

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
