import csv
from pathlib import Path

REQUIRED_COLUMNS = ("text", "label")


class DatasetError(ValueError):
    """Raised when a dataset file is missing or malformed."""


def load_dataset(path: Path) -> tuple[list[str], list[str]]:
    """Read a UTF-8 CSV with `text` and `label` columns. Rows with blank text or label are rejected."""
    path = Path(path)
    if not path.is_file():
        raise DatasetError(f"dataset file not found: {path}")
    texts: list[str] = []
    labels: list[str] = []
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        missing = [c for c in REQUIRED_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise DatasetError(f"dataset is missing required columns: {missing}")
        for line_no, row in enumerate(reader, start=2):
            text = (row.get("text") or "").strip()
            label = (row.get("label") or "").strip()
            if not text or not label:
                raise DatasetError(f"blank text or label at line {line_no}")
            texts.append(text)
            labels.append(label)
    if not texts:
        raise DatasetError("dataset has no rows")
    return texts, labels
