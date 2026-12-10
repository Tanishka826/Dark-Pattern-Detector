import copy
import json
from pathlib import Path

import pytest

from app.aggregation import Aggregator, classify_elements
from app.ml.training import train_model
from app.rules import RuleEngine, RuleStatus
from app.signals import ExtractionError, MappingConfig, PairHint, classifier_inputs, map_extraction, parse_extraction
from app.signals import cli as signals_cli

SAMPLE_PATH = Path(__file__).parent / "fixtures" / "extraction_sample.json"
PAIR = PairHint(pair_id="popup", accept_element_id="e29", decline_element_id="e30")
PAIR_PAGE = PairHint(pair_id="page", accept_element_id="e15", decline_element_id="e16")


@pytest.fixture
def sample():
    return json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))


def el(payload, eid):
    return next(e for e in payload["elements"] if e["id"] == eid)


def options_by_id(result):
    return {o.element_id: o for o in (result.signals.options or [])}


def fields(result):
    return {f.field: f for f in result.fields}


# =============================================================== valid mappings
def test_checkboxes_map_to_options_with_extension_ids_unchanged(sample):
    r = map_extraction(sample)
    opts = options_by_id(r)
    assert list(opts) == ["e2", "e4", "e6", "e8", "e14"]  # checkboxes only, document order, ids verbatim
    assert opts["e2"].label == "Add gift wrap +₹49"
    assert opts["e4"].label == "Add insurance +₹99"
    assert fields(r)["options"].status == "mapped" and fields(r)["options"].count == 5


def test_preselected_only_where_markup_settles_it(sample):
    opts = options_by_id(map_extraction(sample))
    assert opts["e2"].preselected is True  # markup checked, still checked
    assert opts["e4"].preselected is False  # markup unchecked and unchecked
    assert opts["e6"].preselected is True
    assert opts["e8"].preselected is True  # visually hidden native checkbox, still observed via markup
    assert opts["e14"].preselected is None  # ARIA control: nothing observable


def test_script_or_user_checked_box_is_unknown_not_false(sample):
    s = el(sample, "e4")["state"]
    s.update(checked=True, preselected=False, changed_since_load=True)
    r = map_extraction(sample)
    assert options_by_id(r)["e4"].preselected is None
    note = next(n for n in r.option_notes if n.element_id == "e4")
    assert note.preselected == "unknown" and "script or by the user" in note.preselected_reason


def test_markup_checked_but_user_unchecked_is_still_reported_preselected(sample):
    s = el(sample, "e2")["state"]
    s.update(checked=False, preselected=True, changed_since_load=True)
    r = map_extraction(sample)
    assert options_by_id(r)["e2"].preselected is True
    assert next(n for n in r.option_notes if n.element_id == "e2").preselected == "observed"


def test_cost_and_commitment_are_never_invented_or_parsed_from_label_text(sample):
    r = map_extraction(sample)
    gift = options_by_id(r)["e2"]
    assert "49" in gift.label  # the price is visible in the text...
    assert gift.cost_amount is None and gift.is_commitment is None  # ...but is not turned into a value
    assert all(o.cost_amount is None and o.is_commitment is None for o in r.signals.options)
    assert all(n.cost_amount == "unavailable" and n.is_commitment == "unavailable" for n in r.option_notes)
    assert any("insufficient_signals" in w for w in r.warnings)


def test_radios_excluded_by_default_and_mappable_on_request(sample):
    r = map_extraction(sample)
    assert "e10" not in options_by_id(r)
    assert any("radio" in w for w in r.warnings)
    opts = options_by_id(map_extraction(sample, config=MappingConfig(include_radios=True)))
    assert opts["e10"].preselected is True and opts["e12"].preselected is False


def test_unavailable_signals_are_reported_not_fabricated(sample):
    r = map_extraction(sample)
    f = fields(r)
    for name in ("cart_lines", "price_observations", "prompt_events"):
        assert f[name].status == "not_available"
    assert r.signals.cart_lines is None and r.signals.price_observations is None and r.signals.prompt_events is None
    assert f["control_pairs"].status == "needs_designation" and r.signals.control_pairs is None
    assert [x.field for x in r.fields] == ["options", "cart_lines", "control_pairs", "price_observations", "prompt_events"]


def test_no_checkboxes_means_none_observed_not_an_empty_claim(sample):
    sample["elements"] = [e for e in sample["elements"] if e["kind"] not in ("checkbox", "radio")]
    kept = {e["id"] for e in sample["elements"]}
    for e in sample["elements"]:
        if e["parent_id"] not in kept:
            e["parent_id"] = None
    r = map_extraction(sample)
    assert r.signals.options is None and fields(r)["options"].status == "none_observed"
    assert "not conclusive" not in fields(r)["options"].reason
    sample["stats"]["truncated"] = True
    r2 = map_extraction(sample)
    assert "not conclusive" in fields(r2)["options"].reason and r2.source.extraction_truncated is True
    assert any("truncated" in w for w in r2.warnings)


def test_label_source_is_recorded_and_empty_labels_stay_unknown(sample):
    e2 = el(sample, "e2")  # no label text, no own text, no aria label -> unknown
    e2["label_text"], e2["text"], e2["aria_label"] = "", "", None
    r = map_extraction(sample)
    assert options_by_id(r)["e2"].label is None
    assert next(n for n in r.option_notes if n.element_id == "e2").label_source == "none"
    assert next(n for n in r.option_notes if n.element_id == "e4").label_source == "label_text"


# =============================================================== control pairs (explicit designation only)
def test_designated_pair_uses_exactly_the_observed_style_values(sample):
    r = map_extraction(sample, [PAIR_PAGE])
    pair = r.signals.control_pairs[0]
    assert pair.pair_id == "page"
    assert (pair.accept.element_id, pair.decline.element_id) == ("e15", "e16")
    assert (pair.accept.contrast_ratio, pair.accept.font_weight, pair.accept.width_px, pair.accept.height_px) == (3.03, 700, 220, 48)
    assert (pair.decline.contrast_ratio, pair.decline.font_weight, pair.decline.width_px, pair.decline.height_px) == (2.32, 400, 198.2, 14)
    assert pair.decline.label.startswith("No thanks")
    assert fields(r)["control_pairs"].status == "mapped"
    assert r.pairs[0].accept_element_id == "e15"


def test_missing_style_measurements_stay_none_never_zero_or_default(sample):
    d = el(sample, "e16")
    d["style"]["contrast_ratio"], d["style"]["font_weight"], d["rect"]["width"] = None, None, 0
    r = map_extraction(sample, [PAIR_PAGE])
    v = r.signals.control_pairs[0].decline
    assert (v.contrast_ratio, v.font_weight, v.width_px) == (None, None, None) and v.height_px == 14
    report = RuleEngine().evaluate(r.signals)
    ii = next(x for x in report.results if x.rule_id == "II-001")
    assert ii.status is RuleStatus.INSUFFICIENT_SIGNALS  # missing evidence is not treated as evidence


@pytest.mark.parametrize(
    "hint, message",
    [
        (PairHint(pair_id="p", accept_element_id="e15", decline_element_id="e999"), "not in this extraction"),
        (PairHint(pair_id="p", accept_element_id="e999", decline_element_id="e16"), "not in this extraction"),
        (PairHint(pair_id="p", accept_element_id="e15", decline_element_id="e15"), "different elements"),
        (PairHint(pair_id="p", accept_element_id="e2", decline_element_id="e16"), "is a checkbox"),
        (PairHint(pair_id="p", accept_element_id="e15", decline_element_id="e3"), "is a label"),
    ],
)
def test_invalid_pair_designations_raise(sample, hint, message):
    with pytest.raises(ValueError, match=message):
        map_extraction(sample, [hint])


def test_duplicate_pair_ids_raise(sample):
    with pytest.raises(ValueError, match="duplicate pair_id"):
        map_extraction(sample, [PAIR, PairHint(pair_id="popup", accept_element_id="e15", decline_element_id="e16")])


def test_pair_hint_model_validation():
    with pytest.raises(Exception):
        PairHint(pair_id="", accept_element_id="e1", decline_element_id="e2")
    with pytest.raises(Exception):
        PairHint(pair_id="p", accept_element_id="e1", decline_element_id="e2", extra="x")  # type: ignore[call-arg]


# =============================================================== invalid input / robustness
def test_invalid_payload_raises_extraction_error(sample):
    sample["elements"][0]["rect"]["width"] = -1
    with pytest.raises(ExtractionError):
        map_extraction(sample)
    with pytest.raises(ExtractionError):
        map_extraction("not json object")  # type: ignore[arg-type]
    with pytest.raises(ExtractionError):
        classifier_inputs({"schema_version": "9.9.9"})


def test_mapping_is_repeatable_and_does_not_mutate_input(sample):
    before = copy.deepcopy(sample)
    a, b = map_extraction(sample, [PAIR]), map_extraction(sample, [PAIR])
    assert a == b and a.model_dump_json() == b.model_dump_json()
    assert sample == before


def test_accepts_an_already_parsed_extraction(sample):
    assert map_extraction(parse_extraction(sample)) == map_extraction(sample)


# =============================================================== element-id consistency
def test_every_mapped_id_exists_in_the_extraction_and_is_unchanged(sample):
    r = map_extraction(sample, [PAIR, PAIR_PAGE], MappingConfig(include_radios=True))
    extraction_ids = {e["id"] for e in sample["elements"]}
    assert {o.element_id for o in r.signals.options} <= extraction_ids
    for p in r.signals.control_pairs:
        assert {p.accept.element_id, p.decline.element_id} <= extraction_ids
    assert set(r.element_kinds) == extraction_ids
    assert {n.element_id for n in r.option_notes} == {o.element_id for o in r.signals.options}
    # kind recorded for each id matches the extraction
    assert all(r.element_kinds[e["id"]] == e["kind"] for e in sample["elements"])


def test_classifier_inputs_use_the_same_ids_and_label_text(sample):
    pairs = classifier_inputs(sample)
    ids = [i for i, _ in pairs]
    assert ids == sorted(ids, key=lambda x: int(x[1:]))  # document order
    assert set(ids) <= {e["id"] for e in sample["elements"]}
    text = dict(pairs)
    assert text["e2"] == "Add gift wrap +₹49"  # checkbox -> its label text
    assert text["e15"] == "Place order"
    assert all(t.strip() for _, t in pairs)  # never an empty string


def test_classifier_inputs_skip_elements_without_text(sample):
    el(sample, "e16")["text"] = "   "
    assert "e16" not in dict(classifier_inputs(sample))


def test_element_ids_for_resolves_subjects_back_to_page_elements(sample):
    r = map_extraction(sample, [PAIR_PAGE])
    assert r.element_ids_for("element", "e2") == ("e2",)
    assert r.element_ids_for("element", "e404") == ()
    assert r.element_ids_for("control_pair", "page") == ("e15", "e16")
    assert r.element_ids_for("control_pair", "nope") == ()
    for kind in ("cart_line", "price_component", "prompt", "page"):
        assert r.element_ids_for(kind, "e2") == ()
    assert r.element_ids_for("element", None) == ()


def test_signal_paths_resolve_to_element_and_pair_ids(sample):
    r = map_extraction(sample, [PAIR_PAGE])
    assert r.resolve_signal_path("options[0].cost_amount_or_is_commitment") == "e2"
    assert r.resolve_signal_path("options[4].preselected") == "e14"
    assert r.resolve_signal_path("control_pairs[0].contrast") == "page"
    for bad in ("options[99].x", "cart_lines[0].added_by_user", "options", "control_pairs[1].size"):
        assert r.resolve_signal_path(bad) is None


# =============================================================== regression guards (audit G6/G7)
def test_truncated_extraction_with_mapped_options_still_warns(sample):
    sample["stats"]["truncated"] = True
    r = map_extraction(sample)
    assert fields(r)["options"].status == "mapped" and r.source.extraction_truncated is True
    assert any("truncated" in w for w in r.warnings)


def test_link_elements_can_be_designated_as_pair_members(sample):
    link_ids = [e["id"] for e in sample["elements"] if e["kind"] == "link"]
    assert len(link_ids) >= 2
    r = map_extraction(sample, [PairHint(pair_id="links", accept_element_id=link_ids[0], decline_element_id=link_ids[1])])
    assert r.element_ids_for("control_pair", "links") == (link_ids[0], link_ids[1])


def test_wording_about_carts_prices_prompts_and_choices_is_never_turned_into_signals(sample):
    el(sample, "e16")["text"] = "Remove item. Added to your cart: Warranty Rs. 1,299 + shipping Rs. 49 (3rd reminder)"
    el(sample, "e29")["text"] = "Yes, add insurance"
    r = map_extraction(sample)
    dumped = r.signals.model_dump(exclude_none=True)
    assert set(dumped) == {"options"}  # nothing else was observed, so nothing else is populated
    assert r.signals.control_pairs is None and r.signals.cart_lines is None
    assert r.signals.price_observations is None and r.signals.prompt_events is None
    assert all(o.cost_amount is None and o.is_commitment is None for o in r.signals.options)
    one = map_extraction(sample, [PairHint(pair_id="p", accept_element_id="e29", decline_element_id="e30")])
    assert [p.pair_id for p in one.signals.control_pairs] == ["p"]  # only the designated pair, no others inferred
    assert one.signals.cart_lines is None and one.signals.price_observations is None and one.signals.prompt_events is None


# =============================================================== end to end through rules and aggregation
@pytest.fixture(scope="module")
def trained(smoke_dataset_path):
    return train_model("logreg", smoke_dataset_path)[0]  # illustrative data: wiring check only


def test_ids_survive_extraction_mapping_rules_and_aggregation(sample, trained):
    mapping = map_extraction(sample, [PAIR, PAIR_PAGE])
    rules = RuleEngine().evaluate(mapping.signals)
    by_rule = {r.rule_id: r for r in rules.results}

    # II-001 fires from the real extracted measurements for both designated pairs
    assert by_rule["II-001"].status is RuleStatus.TRIGGERED
    assert [e.element_id for e in by_rule["II-001"].evidence] == ["popup", "page"]

    # BS-001 cannot conclude: preselected options exist but cost/commitment are unavailable
    bs1 = by_rule["BS-001"]
    assert bs1.status is RuleStatus.INSUFFICIENT_SIGNALS
    assert {mapping.resolve_signal_path(p) for p in bs1.missing_signals} == {"e2", "e6", "e8", "e14"}
    # BS-002 / DP-001 / NG-001: signals not available at all
    for rid in ("BS-002", "DP-001", "NG-001"):
        assert by_rule[rid].status is RuleStatus.INSUFFICIENT_SIGNALS

    preds = classify_elements(trained, classifier_inputs(sample))
    report = Aggregator().aggregate(predictions=preds, rule_report=rules)

    extraction_ids = {e["id"] for e in sample["elements"]}
    pair_findings = [f for f in report.findings if f.subject_kind == "control_pair"]
    assert {f.subject_id for f in pair_findings} == {"popup", "page"}
    for f in pair_findings:
        ids = mapping.element_ids_for(f.subject_kind, f.subject_id)
        assert len(ids) == 2 and set(ids) <= extraction_ids
    for f in (*report.findings, *report.superseded):
        if f.subject_kind == "element":
            assert f.subject_id in extraction_ids
            assert mapping.element_ids_for("element", f.subject_id) == (f.subject_id,)
    assert {p.element_id for p in preds} == {i for i, _ in classifier_inputs(sample)} <= extraction_ids
    assert report.outcome == "findings_reported"
    assert any("insufficient_signals" in w for w in report.coverage_warnings)


def test_empty_rule_signals_never_look_like_a_clean_page(sample):
    sample["elements"] = []
    mapping = map_extraction(sample)
    assert mapping.signals.options is None and mapping.signals.control_pairs is None
    report = Aggregator().aggregate(rule_report=RuleEngine().evaluate(mapping.signals))
    assert report.outcome == "no_findings_reported"
    assert "not evidence that the page is safe or compliant" in " ".join(report.coverage_warnings)


# =============================================================== CLI (offline)
def test_cli_prints_mapping_and_rule_statuses(capsys, tmp_path):
    pairs = tmp_path / "pairs.json"
    pairs.write_text(json.dumps([PAIR.model_dump()]), encoding="utf-8")
    assert signals_cli.main([str(SAMPLE_PATH), "--pairs", str(pairs)]) == 0
    out = json.loads(capsys.readouterr().out)
    rules = {r["rule_id"]: r for r in out["rules"]}
    assert rules["II-001"]["status"] == "triggered" and rules["II-001"]["evidence_subjects"] == ["popup"]
    assert {m["refers_to"] for m in rules["BS-001"]["missing_signals"]} == {"e2", "e6", "e8", "e14"}
    assert {f["field"]: f["status"] for f in out["fields"]}["cart_lines"] == "not_available"
    assert "not a legal determination" in out["disclaimer"]


def test_cli_reports_errors_with_exit_code_2(capsys, tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    wrong_schema = tmp_path / "wrong.json"
    wrong_schema.write_text(json.dumps({"schema_version": "9.0.0"}), encoding="utf-8")
    bad_pairs = tmp_path / "pairs.json"
    bad_pairs.write_text(json.dumps([{"pair_id": "p", "accept_element_id": "e1", "decline_element_id": "e1"}]), encoding="utf-8")
    for args in ([str(tmp_path / "missing.json")], [str(bad)], [str(wrong_schema)], [str(SAMPLE_PATH), "--pairs", str(bad_pairs)]):
        assert signals_cli.main(args) == 2
        assert capsys.readouterr().err.startswith("error:")


# =============================================================== local-only guarantee
def test_signals_package_has_no_network_code():
    banned = ("import socket", "import urllib", "import requests", "import httpx", "http.client", "import aiohttp", "websockets", "import ssl")
    for path in (Path(__file__).parents[1] / "app" / "signals").glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert not [b for b in banned if b in text], path.name
