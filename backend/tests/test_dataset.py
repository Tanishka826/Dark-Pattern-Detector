import pytest

from app.ml.dataset import DatasetError, load_dataset
from app.ml.labels import ILLUSTRATIVE_LABELS


def test_loads_smoke_dataset(smoke_dataset_path):
    texts, labels = load_dataset(smoke_dataset_path)
    assert len(texts) == len(labels) == 40
    assert set(labels) == set(ILLUSTRATIVE_LABELS)


def test_missing_file(tmp_path):
    with pytest.raises(DatasetError, match="not found"):
        load_dataset(tmp_path / "nope.csv")


def test_missing_columns(tmp_path):
    p = tmp_path / "bad.csv"
    p.write_text("foo,bar\n1,2\n", encoding="utf-8")
    with pytest.raises(DatasetError, match="missing required columns"):
        load_dataset(p)


def test_blank_value_rejected(tmp_path):
    p = tmp_path / "blank.csv"
    p.write_text("text,label\nhello,\n", encoding="utf-8")
    with pytest.raises(DatasetError, match="blank"):
        load_dataset(p)


def test_empty_dataset(tmp_path):
    p = tmp_path / "empty.csv"
    p.write_text("text,label\n", encoding="utf-8")
    with pytest.raises(DatasetError, match="no rows"):
        load_dataset(p)
