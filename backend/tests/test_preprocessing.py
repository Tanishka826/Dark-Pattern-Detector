import pytest

from app.ml.preprocessing import MAX_CHARS, normalize_text


def test_lowercases_and_collapses_whitespace():
    assert normalize_text("  Hurry!\n  SALE   ends\tsoon ") == "hurry! sale ends soon"


def test_keeps_digits_and_punctuation():
    assert normalize_text("Only 3 left - 00:09:59") == "only 3 left - 00:09:59"


def test_unicode_normalisation():
    assert normalize_text("ＳＡＬＥ") == "sale"


def test_truncates_long_text():
    assert len(normalize_text("a" * (MAX_CHARS + 500))) == MAX_CHARS


def test_rejects_non_string():
    with pytest.raises(TypeError):
        normalize_text(123)  # type: ignore[arg-type]
