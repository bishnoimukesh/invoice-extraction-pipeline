"""A dataset is a folder of page files plus labels.jsonl.

Each label row is {"id", "file", "group", "labels"}. In "labels", null means the field is
not on the invoice; a missing key means nobody labelled it, so it is not scored.
"group" is the layout, which lets us split without the same layout on both sides.
"""

import json
from dataclasses import dataclass
from pathlib import Path

from .schema import FIELD_KINDS


@dataclass(frozen=True)
class Document:
    id: str
    path: Path
    group: str
    labels: dict[str, str | None]
    items: list[dict] | None = None  # Rows of the item table, when they are labelled.


def load(root: Path) -> list[Document]:
    docs = []
    for line in (root / "labels.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        unknown = set(row["labels"]) - set(FIELD_KINDS)
        if unknown:
            raise ValueError(f"{row['id']}: unknown fields {sorted(unknown)}")
        docs.append(Document(row["id"], root / row["file"], row["group"], row["labels"],
                             row.get("items")))
    if len({d.id for d in docs}) != len(docs):
        raise ValueError("duplicate document ids")
    return docs
