from dataclasses import dataclass
from math import isfinite
from typing import Sequence

from app.ml.interface import Prediction, TextClassifier

MAX_TEXT_CHARS = 300


class AggregationInputError(ValueError):
    """Raised when the inputs to the aggregator are malformed or ambiguous."""


@dataclass(frozen=True)
class ElementPrediction:
    """A classifier Prediction tied to the page element whose text was classified."""

    element_id: str
    prediction: Prediction
    text: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.element_id, str) or not self.element_id.strip():
            raise AggregationInputError("element_id must be a non-empty string")
        p = self.prediction
        if not isinstance(p, Prediction):
            raise AggregationInputError("prediction must be an app.ml.interface.Prediction")
        if p.label not in p.scores:
            raise AggregationInputError(f"label {p.label!r} missing from prediction scores")
        if not (isfinite(p.score) and 0.0 <= p.score <= 1.0):
            raise AggregationInputError(f"prediction score must be in [0, 1], got {p.score}")


def classify_elements(classifier: TextClassifier, elements: Sequence[tuple[str, str]]) -> list[ElementPrediction]:
    """Run a fitted classifier over (element_id, text) pairs and keep the element association."""
    if not elements:
        return []
    preds = classifier.predict([text for _, text in elements])
    return [ElementPrediction(eid, p, text) for (eid, text), p in zip(elements, preds)]


def truncate(text: str | None) -> str | None:
    return None if text is None else text[:MAX_TEXT_CHARS]
