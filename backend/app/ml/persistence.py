"""Save/load fitted classifiers.

SECURITY: artifacts are joblib (pickle) files. Only load files you created yourself; loading an
untrusted pickle can execute arbitrary code.
"""
from dataclasses import asdict
from pathlib import Path

import joblib

from app.ml.baselines import MODEL_KEYS, SklearnTextClassifier
from app.ml.interface import NotFittedError, TextClassifier, TrainingMetadata

FORMAT_VERSION = 1
ARTIFACT_KIND = "sklearn_tfidf"


class ModelLoadError(RuntimeError):
    """Raised when a model artifact is missing, corrupt, or incompatible."""


def save_model(classifier: SklearnTextClassifier, path: Path, metadata: TrainingMetadata) -> Path:
    if not classifier.is_fitted:
        raise NotFittedError("refusing to save an unfitted model")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    artifact = {
        "format_version": FORMAT_VERSION,
        "kind": ARTIFACT_KIND,
        "model_key": classifier.model_key,
        "pipeline": classifier.pipeline,
        "metadata": asdict(metadata),
    }
    joblib.dump(artifact, path)
    return path


def load_model(path: Path) -> tuple[TextClassifier, TrainingMetadata]:
    path = Path(path)
    if not path.is_file():
        raise ModelLoadError(f"model file not found: {path}")
    try:
        artifact = joblib.load(path)
    except Exception as exc:  # corrupt or incompatible pickle
        raise ModelLoadError(f"could not read model file {path}: {exc}") from exc
    if not isinstance(artifact, dict):
        raise ModelLoadError("model artifact has unexpected structure")
    if artifact.get("format_version") != FORMAT_VERSION or artifact.get("kind") != ARTIFACT_KIND:
        raise ModelLoadError("unsupported model artifact format")
    model_key = artifact.get("model_key")
    if model_key not in MODEL_KEYS:
        raise ModelLoadError(f"unknown model_key in artifact: {model_key!r}")
    try:
        metadata = TrainingMetadata(**artifact["metadata"])
        classifier = SklearnTextClassifier.from_fitted_pipeline(model_key, artifact["pipeline"])
    except Exception as exc:
        raise ModelLoadError(f"invalid model artifact: {exc}") from exc
    return classifier, metadata
