"""Training entry point.

    PYTHONPATH=backend python -m app.ml.training --model logreg
"""
import argparse
from datetime import datetime, timezone
from pathlib import Path

import sklearn

from app.config import get_settings
from app.ml.baselines import MODEL_KEYS, SklearnTextClassifier, create_classifier
from app.ml.dataset import load_dataset
from app.ml.interface import TrainingMetadata
from app.ml.persistence import save_model

SMOKE_TEST_NOTE = (
    "Illustrative, hand-written smoke-test data. Verifies the pipeline runs; "
    "it is not a real-world dataset and supports no accuracy claims."
)


def model_path(model_dir: Path, model_key: str) -> Path:
    return Path(model_dir) / f"{model_key}.joblib"


def train_model(model_key: str, dataset_path: Path, dataset_note: str = "") -> tuple[SklearnTextClassifier, TrainingMetadata]:
    texts, labels = load_dataset(dataset_path)
    classifier = create_classifier(model_key).fit(texts, labels)
    metadata = TrainingMetadata(
        model_key=model_key,
        n_examples=len(texts),
        dataset_name=Path(dataset_path).name,
        dataset_note=dataset_note,
        trained_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        sklearn_version=sklearn.__version__,
    )
    return classifier, metadata


def train_and_save(model_key: str, dataset_path: Path, model_dir: Path, dataset_note: str = "") -> Path:
    classifier, metadata = train_model(model_key, dataset_path, dataset_note)
    return save_model(classifier, model_path(model_dir, model_key), metadata)


def main(argv: list[str] | None = None) -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(description="Train a TF-IDF baseline text classifier.")
    parser.add_argument("--model", choices=MODEL_KEYS, default="logreg")
    parser.add_argument("--dataset", type=Path, default=settings.dataset_path)
    parser.add_argument("--model-dir", type=Path, default=settings.model_dir)
    args = parser.parse_args(argv)

    note = SMOKE_TEST_NOTE if "smoke_test" in str(args.dataset) else ""
    out = train_and_save(args.model, args.dataset, args.model_dir, note)
    print(f"Saved {args.model} model to {out}")
    if note:
        print(f"NOTE: {note}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
