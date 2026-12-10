import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.svm import LinearSVC

from app.ml.interface import NotFittedError, Prediction, TextClassifier
from app.ml.preprocessing import normalize_batch

MODEL_KEYS = ("logreg", "linear_svm")


def _build_pipeline(model_key: str, random_state: int) -> Pipeline:
    # Preprocessing is applied by the classifier before the pipeline, so the vectorizer must not re-lowercase.
    tfidf = TfidfVectorizer(lowercase=False, ngram_range=(1, 2), sublinear_tf=True)
    if model_key == "logreg":
        clf = LogisticRegression(max_iter=1000, class_weight="balanced", random_state=random_state)
    elif model_key == "linear_svm":
        clf = LinearSVC(class_weight="balanced", random_state=random_state)
    else:
        raise ValueError(f"Unknown model_key {model_key!r}; expected one of {MODEL_KEYS}")
    return Pipeline([("tfidf", tfidf), ("clf", clf)])


def _softmax(x: np.ndarray) -> np.ndarray:
    z = x - x.max(axis=1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=1, keepdims=True)


class SklearnTextClassifier(TextClassifier):
    """TF-IDF (word 1-2 grams) + Logistic Regression or Linear SVM."""

    def __init__(self, model_key: str, random_state: int = 42):
        self.model_key = model_key
        self.random_state = random_state
        self._pipeline: Pipeline | None = _build_pipeline(model_key, random_state)
        self._fitted = False

    @classmethod
    def from_fitted_pipeline(cls, model_key: str, pipeline: Pipeline) -> "SklearnTextClassifier":
        obj = cls(model_key)
        obj._pipeline = pipeline
        obj._fitted = True
        return obj

    @property
    def pipeline(self) -> Pipeline:
        return self._pipeline

    @property
    def name(self) -> str:
        return f"tfidf_{self.model_key}"

    @property
    def is_fitted(self) -> bool:
        return self._fitted

    @property
    def labels(self) -> list[str]:
        self._require_fitted()
        return [str(c) for c in self._pipeline.classes_]

    def _require_fitted(self) -> None:
        if not self._fitted:
            raise NotFittedError(f"{self.name} is not fitted")

    def fit(self, texts: list[str], labels: list[str]) -> "SklearnTextClassifier":
        if len(texts) != len(labels):
            raise ValueError(f"texts ({len(texts)}) and labels ({len(labels)}) differ in length")
        if len(texts) == 0:
            raise ValueError("cannot fit on an empty dataset")
        if len(set(labels)) < 2:
            raise ValueError("need at least 2 distinct labels to fit a classifier")
        self._pipeline.fit(normalize_batch(texts), list(labels))
        self._fitted = True
        return self

    def predict(self, texts: list[str]) -> list[Prediction]:
        self._require_fitted()
        if not texts:
            return []
        x = normalize_batch(texts)
        classes = self.labels
        if self.model_key == "logreg":
            probs = self._pipeline.predict_proba(x)
            score_type = "probability"
        else:
            margins = np.asarray(self._pipeline.decision_function(x))
            if margins.ndim == 1:  # binary case: single margin for classes_[1]
                margins = np.column_stack([-margins, margins])
            probs = _softmax(margins)
            score_type = "margin_softmax"
        out = []
        for row in probs:
            best = int(np.argmax(row))
            out.append(
                Prediction(
                    label=classes[best],
                    score=float(row[best]),
                    scores={c: float(p) for c, p in zip(classes, row)},
                    score_type=score_type,
                    model_name=self.name,
                )
            )
        return out


def create_classifier(model_key: str, random_state: int = 42) -> SklearnTextClassifier:
    return SklearnTextClassifier(model_key, random_state=random_state)
