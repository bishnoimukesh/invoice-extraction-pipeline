"""Stop a change that makes extraction worse, by comparing it with saved results field by field."""

from .score import CORRECT


def snapshot(rows: dict[str, dict]) -> dict:
    models = {row["model"] for row in rows.values()}
    if len(models) != 1:
        raise ValueError(f"expected results from one model, found {sorted(models)}")
    return {
        "model": models.pop(),
        "outcomes": {name: rows[name]["outcomes"] for name in sorted(rows)},
    }


def steady(first: dict, second: dict) -> dict:
    """A baseline from two runs of the same code. Fields that differ by luck are not compared."""
    if first["model"] != second["model"] or first["outcomes"].keys() != second["outcomes"].keys():
        raise ValueError("the two runs must use the same model and invoices")
    return {
        "model": first["model"],
        "outcomes": {
            name: {
                field: outcome
                if (outcome in CORRECT) == (second["outcomes"][name].get(field) in CORRECT)
                else "unsteady"
                for field, outcome in fields.items()
            }
            for name, fields in first["outcomes"].items()
        },
    }


def compare(baseline: dict, now: dict, allowed: float = 0.03) -> tuple[bool, str]:
    """Pass unless more fields broke than were fixed, beyond a small allowance for luck."""
    if baseline["model"] != now["model"]:
        return False, f"The baseline is for {baseline['model']}, not {now['model']}."
    if missing := baseline["outcomes"].keys() - now["outcomes"].keys():
        return False, f"No result for {', '.join(sorted(missing))}."
    broke, fixed, total = [], [], 0
    for document, fields in baseline["outcomes"].items():
        for field, before in fields.items():
            if before == "unsteady":
                continue
            total += 1
            after = now["outcomes"][document].get(field, "missing")
            if (before in CORRECT) != (after in CORRECT):
                (broke if before in CORRECT else fixed).append(f"{document} {field}: {after}")
    good = len(broke) - len(fixed) <= allowed * total
    lines = [
        f"{'PASS' if good else 'FAIL'}: {len(broke)} of {total} fields broke and "
        f"{len(fixed)} were fixed. The allowed net loss is {int(allowed * total)}.",
        *(f"- broke: {x}" for x in broke), *(f"- fixed: {x}" for x in fixed),
    ]
    return good, "\n".join(lines)
