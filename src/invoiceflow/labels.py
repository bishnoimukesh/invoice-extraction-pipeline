"""Turn reviews into labelled data, so that corrections can test and train the next version."""

import json
import shutil
from pathlib import Path

from psycopg import Connection

from invoicebench.schema import FIELD_KINDS

from .storage import LocalStorage


def export(conn: Connection, storage: LocalStorage, out: Path) -> dict[str, int]:
    """Write the newest review of every invoice as a benchmark folder. Return simple counts.

    Values nobody had to check are left out: they are the machine's own answers, and learning from
    them would only repeat its mistakes.
    """
    rows = conn.execute(
        "SELECT DISTINCT ON (j.id) d.id, d.sha256, d.suffix, r.fields, r.changed, e.fields, "
        "e.reason, r.items, e.items FROM reviews r JOIN jobs j ON j.id = r.job_id "
        "JOIN documents d ON d.id = j.document_id JOIN extractions e ON e.job_id = j.id "
        "ORDER BY j.id, r.id DESC"
    ).fetchall()
    if (out / "labels.jsonl").exists():
        raise ValueError(f"{out} already has labels; choose a new folder")
    out.mkdir(parents=True, exist_ok=True)
    counts = {"documents": 0, "labels": 0, "corrections": 0}
    with (out / "labels.jsonl").open("w", encoding="utf-8", newline="\n") as f:
        for document_id, sha256, suffix, person, changed, machine, reason, rows_now, table in rows:
            checked = [
                name for name in FIELD_KINDS
                if name in changed or reason == "random check"
                or not machine.get(name, {}).get("trusted")
            ]
            check_rows = rows_now is not None and (
                "items" in changed or reason == "random check" or not (table or {}).get("trusted")
            )
            if not checked and not check_rows:
                continue
            name = f"{document_id}{suffix}"
            shutil.copyfile(storage.path(sha256, suffix), out / name)
            labels = {field: person[field] for field in checked}
            # The seller stands in for the layout, so one seller never appears on both sides.
            group = (person.get("vendor_name") or str(document_id)).casefold()
            row = {"id": str(document_id), "file": name, "group": group, "labels": labels}
            if check_rows:
                row["items"] = rows_now
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            counts["documents"] += 1
            counts["labels"] += len(labels)
            counts["corrections"] += len(changed)
    return counts
