import joblib
import pytest

from app.ml.baselines import MODEL_KEYS, create_classifier
from app.ml.interface import NotFittedError, TrainingMetadata
from app.ml.persistence import ModelLoadError, load_model, save_model
from app.ml.training import train_model

PROBES = ["Only 2 left in stock", "Add to cart", "No thanks, I don't want to save money", "Sale ends in 00:09:59"]


@pytest.mark.parametrize("model_key", MODEL_KEYS)
def test_roundtrip_gives_identical_predictions(model_key, smoke_dataset_path, tmp_path):
    clf, meta = train_model(model_key, smoke_dataset_path, dataset_note="smoke")
    path = save_model(clf, tmp_path / "sub" / f"{model_key}.joblib", meta)
    assert path.is_file()

    loaded, loaded_meta = load_model(path)
    assert loaded.is_fitted
    assert loaded.name == clf.name
    assert loaded.labels == clf.labels
    assert [p.to_dict() for p in loaded.predict(PROBES)] == [p.to_dict() for p in clf.predict(PROBES)]
    assert loaded_meta.model_key == model_key
    assert loaded_meta.n_examples == 40
    assert loaded_meta.dataset_note == "smoke"
    assert loaded_meta.trained_at


def test_refuses_to_save_unfitted(tmp_path):
    with pytest.raises(NotFittedError):
        save_model(create_classifier("logreg"), tmp_path / "m.joblib", TrainingMetadata(model_key="logreg"))


def test_load_missing_file(tmp_path):
    with pytest.raises(ModelLoadError, match="not found"):
        load_model(tmp_path / "missing.joblib")


def test_load_corrupt_file(tmp_path):
    p = tmp_path / "bad.joblib"
    p.write_bytes(b"not a real artifact")
    with pytest.raises(ModelLoadError):
        load_model(p)


def test_load_wrong_structure(tmp_path):
    p = tmp_path / "wrong.joblib"
    joblib.dump({"format_version": 999}, p)
    with pytest.raises(ModelLoadError, match="unsupported"):
        load_model(p)
    joblib.dump([1, 2, 3], p)
    with pytest.raises(ModelLoadError, match="unexpected structure"):
        load_model(p)
