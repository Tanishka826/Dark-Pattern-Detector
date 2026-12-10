import pytest

from app.ml.baselines import MODEL_KEYS, create_classifier
from app.ml.dataset import load_dataset
from app.ml.interface import NotFittedError, Prediction, TextClassifier
from app.ml.labels import ILLUSTRATIVE_LABELS


@pytest.fixture(scope="module")
def data(smoke_dataset_path):
    return load_dataset(smoke_dataset_path)


@pytest.fixture(params=MODEL_KEYS)
def fitted(request, data):
    texts, labels = data
    return create_classifier(request.param).fit(texts, labels)


def test_implements_interface():
    for key in MODEL_KEYS:
        assert isinstance(create_classifier(key), TextClassifier)


def test_unknown_model_key():
    with pytest.raises(ValueError, match="Unknown model_key"):
        create_classifier("random_forest")


def test_unfitted_state():
    clf = create_classifier("logreg")
    assert not clf.is_fitted
    with pytest.raises(NotFittedError):
        clf.predict(["hello"])
    with pytest.raises(NotFittedError):
        _ = clf.labels


def test_fit_validation():
    clf = create_classifier("logreg")
    with pytest.raises(ValueError, match="differ in length"):
        clf.fit(["a", "b"], ["x"])
    with pytest.raises(ValueError, match="empty"):
        clf.fit([], [])
    with pytest.raises(ValueError, match="at least 2"):
        clf.fit(["a", "b"], ["x", "x"])


def test_fit_sets_state_and_labels(fitted):
    assert fitted.is_fitted
    assert set(fitted.labels) == set(ILLUSTRATIVE_LABELS)


def test_prediction_structure(fitted):
    preds = fitted.predict(["Only 2 left in stock", "Add to cart"])
    assert len(preds) == 2
    for p in preds:
        assert isinstance(p, Prediction)
        assert p.label in ILLUSTRATIVE_LABELS
        assert set(p.scores) == set(ILLUSTRATIVE_LABELS)
        assert sum(p.scores.values()) == pytest.approx(1.0)
        assert all(0.0 <= v <= 1.0 for v in p.scores.values())
        assert p.score == pytest.approx(max(p.scores.values()))
        assert p.scores[p.label] == p.score
        assert p.model_name == fitted.name
    d = preds[0].to_dict()
    assert set(d) == {"label", "score", "scores", "score_type", "model_name"}


def test_score_type_matches_model(fitted):
    expected = "probability" if fitted.model_key == "logreg" else "margin_softmax"
    assert fitted.predict_one("hello").score_type == expected


def test_predict_empty_list(fitted):
    assert fitted.predict([]) == []


def test_predict_rejects_non_string(fitted):
    with pytest.raises(TypeError):
        fitted.predict([None])  # type: ignore[list-item]


def test_pipeline_sanity_on_training_data(fitted, data):
    # Pipeline-wiring check only: a linear model should fit its own tiny training set.
    # This says nothing about generalisation or real-world accuracy.
    texts, labels = data
    preds = [p.label for p in fitted.predict(texts)]
    assert sum(a == b for a, b in zip(preds, labels)) / len(labels) > 0.9


def test_binary_case_supported():
    texts = ["only 2 left", "add to cart", "only 1 left", "view cart"]
    labels = ["scarcity", "none", "scarcity", "none"]
    for key in MODEL_KEYS:
        p = create_classifier(key).fit(texts, labels).predict_one("only 3 left")
        assert set(p.scores) == {"scarcity", "none"}
        assert sum(p.scores.values()) == pytest.approx(1.0)
