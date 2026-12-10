import copy
import json
from pathlib import Path

import pytest

from app.signals import ExtractionError, parse_extraction
from app.signals.extraction import MAX_ELEMENTS

SAMPLE_PATH = Path(__file__).parent / "fixtures" / "extraction_sample.json"


@pytest.fixture
def sample():
    return json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))


def element(sample, eid):
    return next(e for e in sample["elements"] if e["id"] == eid)


def test_real_extractor_output_validates(sample):
    ex = parse_extraction(sample)
    assert ex.schema_version == "0.1.0" and len(ex.elements) == 30
    assert [e.id for e in ex.elements] == [f"e{i}" for i in range(1, 31)]
    assert {e.kind for e in ex.elements} == {"dialog", "banner", "checkbox", "radio", "button", "label", "link"}


def test_already_parsed_object_passes_through(sample):
    ex = parse_extraction(sample)
    assert parse_extraction(ex) is ex


def test_unknown_extra_fields_are_ignored_for_forward_compatibility(sample):
    sample["new_top_level_field"] = 1
    element(sample, "e2")["future_field"] = {"x": 1}
    assert len(parse_extraction(sample).elements) == 30


@pytest.mark.parametrize("bad", [None, [], "text", 5, [{"id": "e1"}]])
def test_non_object_payload_rejected(bad):
    with pytest.raises(ExtractionError, match="JSON object"):
        parse_extraction(bad)


@pytest.mark.parametrize("version", ["0.2.0", "1.0.0", "0.10.0", "", "garbage"])
def test_unsupported_schema_versions_rejected(sample, version):
    sample["schema_version"] = version
    with pytest.raises(ExtractionError, match="schema_version|unsupported"):
        parse_extraction(sample)


@pytest.mark.parametrize("key", ["schema_version", "extracted_at", "page", "elements"])
def test_missing_top_level_field_rejected(sample, key):
    del sample[key]
    with pytest.raises(ExtractionError, match=key):
        parse_extraction(sample)


@pytest.mark.parametrize("key", ["id", "kind", "tag", "text", "state", "style", "rect", "depth"])
def test_missing_required_element_field_rejected(sample, key):
    del sample["elements"][0][key]
    with pytest.raises(ExtractionError, match=key):
        parse_extraction(sample)


@pytest.mark.parametrize("bad_id", ["x1", "e0", "e", "E1", "e01", "e1 ", "e-1", "e1;drop"])
def test_malformed_element_ids_rejected(sample, bad_id):
    sample["elements"][0]["id"] = bad_id
    with pytest.raises(ExtractionError):
        parse_extraction(sample)


def test_duplicate_ids_rejected(sample):
    sample["elements"][1]["id"] = sample["elements"][0]["id"]
    with pytest.raises(ExtractionError, match="unique"):
        parse_extraction(sample)


def test_dangling_or_self_parent_rejected(sample):
    element(sample, "e29")["parent_id"] = "e999"
    with pytest.raises(ExtractionError, match="parent_id"):
        parse_extraction(sample)
    sample2 = json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))
    element(sample2, "e29")["parent_id"] = "e29"
    with pytest.raises(ExtractionError, match="parent_id"):
        parse_extraction(sample2)


@pytest.mark.parametrize(
    "path, value",
    [
        (("kind",), "iframe"),
        (("state", "checked"), "yes"),  # strict typing: no string -> bool coercion
        (("state", "preselected"), 1),
        (("style", "contrast_ratio"), 0.5),
        (("style", "contrast_ratio"), 22),
        (("style", "font_weight"), 0),
        (("style", "font_weight"), "bold"),
        (("rect", "width"), -1),
        (("rect", "height"), "tall"),
        (("depth",), -1),
        (("text",), "x" * 1001),
        (("text",), None),
    ],
)
def test_invalid_element_values_rejected(sample, path, value):
    target = element(sample, "e15")
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(ExtractionError):
        parse_extraction(sample)


def test_null_optional_values_are_accepted_as_unknown(sample):
    e = element(sample, "e15")
    e["style"]["contrast_ratio"] = None
    e["style"]["font_weight"] = None
    e["state"]["checked"] = None
    parsed = {x.id: x for x in parse_extraction(sample).elements}["e15"]
    assert parsed.style.contrast_ratio is None and parsed.style.font_weight is None and parsed.state.checked is None


def test_too_many_elements_rejected(sample):
    base = sample["elements"][0]
    sample["elements"] = [dict(copy.deepcopy(base), id=f"e{i + 1}", parent_id=None) for i in range(MAX_ELEMENTS + 1)]
    with pytest.raises(ExtractionError):
        parse_extraction(sample)


def test_error_message_names_the_offending_field(sample):
    sample["elements"][3]["rect"]["width"] = -5
    with pytest.raises(ExtractionError, match=r"elements\.3\.rect\.width"):
        parse_extraction(sample)


# ---- extension <-> backend contract drift guards
EXTRACTOR_JS = Path(__file__).resolve().parents[2] / "extension" / "content" / "extractor.js"


def extractor_schema_version() -> str:
    import re

    return re.search(r'SCHEMA_VERSION = "([^"]+)"', EXTRACTOR_JS.read_text(encoding="utf-8")).group(1)


def test_extractor_schema_version_is_accepted_by_the_backend():
    from app.signals.extraction import SUPPORTED_SCHEMA_PREFIX

    assert extractor_schema_version().startswith(SUPPORTED_SCHEMA_PREFIX)


def test_fixture_was_produced_by_the_current_schema_version(sample):
    assert sample["schema_version"] == extractor_schema_version()
