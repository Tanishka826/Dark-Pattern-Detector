import pytest

from app.config import PROJECT_ROOT, Settings
from app.ml.dataset import DatasetError
from app.ml.persistence import load_model
from app.ml.training import SMOKE_TEST_NOTE, main, model_path, train_and_save, train_model


def test_train_model_returns_fitted_classifier_with_metadata(smoke_dataset_path):
    clf, meta = train_model("logreg", smoke_dataset_path)
    assert clf.is_fitted
    assert meta.n_examples == 40
    assert meta.dataset_name == "illustrative_smoke_test.csv"
    assert meta.sklearn_version
    assert "accuracy" not in str(meta).lower()


def test_train_and_save_writes_loadable_artifact(smoke_dataset_path, tmp_path):
    out = train_and_save("linear_svm", smoke_dataset_path, tmp_path, SMOKE_TEST_NOTE)
    assert out == model_path(tmp_path, "linear_svm")
    clf, meta = load_model(out)
    assert clf.is_fitted
    assert meta.dataset_note == SMOKE_TEST_NOTE


def test_missing_dataset_raises(tmp_path):
    with pytest.raises(DatasetError):
        train_model("logreg", tmp_path / "none.csv")


def test_cli_trains_and_saves(smoke_dataset_path, tmp_path, capsys):
    rc = main(["--model", "logreg", "--dataset", str(smoke_dataset_path), "--model-dir", str(tmp_path)])
    assert rc == 0
    assert (tmp_path / "logreg.joblib").is_file()
    assert "smoke-test" in capsys.readouterr().out.lower()


def test_settings_default_paths_are_project_relative():
    s = Settings()
    assert s.dataset_path == PROJECT_ROOT / "data/smoke_test/illustrative_smoke_test.csv"
    assert s.model_dir == PROJECT_ROOT / "models"
    assert s.dataset_path.is_file()


def test_settings_env_override(monkeypatch, tmp_path):
    monkeypatch.setenv("DPD_MODEL_DIR", "custom_models")
    monkeypatch.setenv("DPD_DATASET_PATH", str(tmp_path / "d.csv"))
    s = Settings()
    assert s.model_dir == PROJECT_ROOT / "custom_models"
    assert s.dataset_path == tmp_path / "d.csv"
