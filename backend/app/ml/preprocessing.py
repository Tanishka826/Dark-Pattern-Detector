import re
import unicodedata

MAX_CHARS = 1000
_WHITESPACE = re.compile(r"\s+")


def normalize_text(text: str) -> str:
    """Normalise raw UI text: NFKC, lowercase, collapse whitespace, truncate.

    Digits and punctuation are kept on purpose; they carry signal (e.g. "only 3 left", "00:09:59").
    """
    if not isinstance(text, str):
        raise TypeError(f"text must be str, got {type(text).__name__}")
    text = unicodedata.normalize("NFKC", text).lower()
    text = _WHITESPACE.sub(" ", text).strip()
    return text[:MAX_CHARS]


def normalize_batch(texts: list[str]) -> list[str]:
    return [normalize_text(t) for t in texts]
