from abc import ABC, abstractmethod
from dataclasses import dataclass, field


class NotFittedError(RuntimeError):
    """Raised when predict() is called before fit() or load."""


@dataclass(frozen=True)
class Prediction:
    """Result for one text.

    `scores` maps every label to a value in [0, 1] summing to 1. `score_type` says what they mean:
    "probability"      -> model-provided class probabilities (not guaranteed to be calibrated)
    "margin_softmax"   -> softmax over SVM margins; a relative ranking, NOT a calibrated probability
    """

    label: str
    score: float
    scores: dict[str, float]
    score_type: str
    model_name: str

    def to_dict(self) -> dict:
        return {
            "label": self.label,
            "score": self.score,
            "scores": dict(self.scores),
            "score_type": self.score_type,
            "model_name": self.model_name,
        }


class TextClassifier(ABC):
    """Contract every text model (sklearn baselines now, transformers later) must satisfy."""

    @property
    @abstractmethod
    def name(self) -> str: ...

    @property
    @abstractmethod
    def labels(self) -> list[str]:
        """Class labels known to the fitted model. Raises NotFittedError if unfitted."""

    @property
    @abstractmethod
    def is_fitted(self) -> bool: ...

    @abstractmethod
    def fit(self, texts: list[str], labels: list[str]) -> "TextClassifier": ...

    @abstractmethod
    def predict(self, texts: list[str]) -> list[Prediction]: ...

    def predict_one(self, text: str) -> Prediction:
        return self.predict([text])[0]


@dataclass
class TrainingMetadata:
    """Provenance stored with a trained model. Intentionally carries no performance numbers."""

    model_key: str
    n_examples: int = 0
    dataset_name: str = ""
    dataset_note: str = ""
    trained_at: str = ""
    sklearn_version: str = ""
    extra: dict = field(default_factory=dict)
