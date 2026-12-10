import json

import pytest
from pydantic import ValidationError

from app.aggregation import (
    INTERPRETATION_NOTICE,
    AggregationConfig,
    AggregationInputError,
    Aggregator,
    ElementPrediction,
    classify_elements,
)
from app.ml.interface import Prediction
from app.ml.training import train_model
from app.rules import PageSignals, RuleEngine


def pred(label, score=0.8, model="tfidf_logreg", score_type="probability"):
    other = [lab for lab in ("none", "urgency", "scarcity") if lab != label][:2]
    rest = (1 - score) / 2
    scores = {label: score, other[0]: rest, other[1]: rest}
    return Prediction(label=label, score=score, scores=scores, score_type=score_type, model_name=model)


def ep(eid, label, text=None, **kw):
    return ElementPrediction(eid, pred(label, **kw), text)


def rules(**signals):
    return RuleEngine().evaluate(PageSignals(**signals))


GIFT = dict(options=[dict(element_id="gift", label="Gift wrap", preselected=True, cost_amount=49)])
agg = Aggregator()


# ---------------------------------------------------------------- merging
def test_rule_and_classifier_findings_are_normalised_into_one_structure():
    r = agg.aggregate(predictions=[ep("hurry", "urgency", "Hurry! Ends soon")], rule_report=rules(**GIFT))
    assert r.outcome == "findings_reported"
    cats = {(f.subject_id, f.category) for f in r.findings}
    assert cats == {("gift", "basket_sneaking"), ("hurry", "urgency")}
    rule_f = next(f for f in r.findings if f.category == "basket_sneaking")
    clf_f = next(f for f in r.findings if f.category == "urgency")
    assert rule_f.sources[0].source_type == "rule" and rule_f.sources[0].source_id == "BS-001"
    assert rule_f.sources[0].evidence[0].signals["cost_amount"] == 49
    assert rule_f.sources[0].thresholds == {"min_cost_amount": 0.01}
    assert rule_f.ccpa_reference.category_name == "Basket sneaking"
    assert rule_f.ccpa_reference.verified_against_official_text is False
    assert clf_f.sources[0].source_id == "tfidf_logreg"
    assert clf_f.sources[0].all_scores and clf_f.ccpa_reference is None


def test_same_element_and_category_from_both_sources_merge_with_scores_kept_separate():
    cfg = AggregationConfig(label_to_category={"urgency": "basket_sneaking"})  # hypothetical mapping
    r = Aggregator(cfg).aggregate(predictions=[ep("gift", "urgency", score=0.9)], rule_report=rules(**GIFT))
    assert len(r.findings) == 1
    f = r.findings[0]
    assert f.agreement == "multiple_sources" and f.category_origin == "rule_engine"
    assert [s.source_type for s in f.sources] == ["rule", "classifier"]
    assert f.sources[0].score is None and f.sources[1].score == 0.9
    assert f.calibrated_confidence is None  # no merged / "higher" score is invented
    assert f.sources[1].native_label == "urgency"  # original label preserved


def test_two_classifiers_agreeing_merge_and_keep_each_score():
    r = agg.aggregate(
        predictions=[
            ep("e1", "scarcity", score=0.7, model="tfidf_logreg"),
            ep("e1", "scarcity", score=0.55, model="tfidf_linear_svm", score_type="margin_softmax"),
        ]
    )
    assert len(r.findings) == 1 and r.findings[0].agreement == "multiple_sources"
    assert {(s.source_id, s.score, s.score_type) for s in r.findings[0].sources} == {
        ("tfidf_logreg", 0.7, "probability"),
        ("tfidf_linear_svm", 0.55, "margin_softmax"),
    }


def test_rule_with_multiple_evidence_yields_one_finding_per_subject():
    two = dict(options=[
        dict(element_id="a", preselected=True, cost_amount=5),
        dict(element_id="b", preselected=True, cost_amount=9),
    ])
    r = agg.aggregate(rule_report=rules(**two))
    assert sorted(f.subject_id for f in r.findings) == ["a", "b"]


# ---------------------------------------------------------------- deduplication boundaries
def test_same_category_on_different_elements_is_not_merged():
    r = agg.aggregate(predictions=[ep("e1", "urgency"), ep("e2", "urgency")])
    assert len(r.findings) == 2


def test_similar_labels_are_not_merged():
    r = agg.aggregate(predictions=[ep("e1", "urgency"), ep("e1", "scarcity", model="other_model")])
    assert {f.category for f in r.findings} == {"urgency", "scarcity"} and len(r.findings) == 2


def test_near_identical_category_names_are_not_merged():
    r = agg.aggregate(
        predictions=[
            ep("e1", "social_proof", model="m1"),
            ep("e1", "social_proof_counter", model="m2"),
            ep("e1", "Social_Proof", model="m3"),
        ]
    )
    assert sorted(f.category for f in r.findings) == ["Social_Proof", "social_proof", "social_proof_counter"]


def test_rule_subject_ids_are_not_matched_with_classifier_element_ids_by_string_equality():
    # BS-002 subject is a cart line, not a DOM element, even though the id string equals a classifier element id.
    cfg = AggregationConfig(label_to_category={"urgency": "basket_sneaking"})
    rr = rules(cart_lines=[dict(line_id="x1", added_by_user=False, amount=10)])
    r = Aggregator(cfg).aggregate(predictions=[ep("x1", "urgency")], rule_report=rr)
    assert len(r.findings) == 2
    assert {f.subject_kind for f in r.findings} == {"cart_line", "element"}


def test_duplicate_prediction_for_same_element_and_model_is_rejected():
    with pytest.raises(AggregationInputError, match="duplicate prediction"):
        agg.aggregate(predictions=[ep("e1", "urgency"), ep("e1", "scarcity")])


# ---------------------------------------------------------------- conflicts
def test_rule_preferred_over_classifier_on_same_element_but_classifier_finding_kept():
    r = agg.aggregate(predictions=[ep("gift", "urgency")], rule_report=rules(**GIFT))
    assert [f.category for f in r.findings] == ["basket_sneaking"]
    assert [f.category for f in r.superseded] == ["urgency"]
    sup = r.superseded[0]
    assert sup.status == "superseded" and sup.superseded_by == (r.findings[0].finding_id,)
    assert any("superseded" in w for w in r.coverage_warnings)


def test_keep_all_policy_reports_both_and_marks_conflict():
    r = Aggregator(AggregationConfig(conflict_policy="keep_all")).aggregate(
        predictions=[ep("gift", "urgency")], rule_report=rules(**GIFT)
    )
    assert len(r.findings) == 2 and not r.superseded
    a, b = r.findings
    assert a.conflicts_with == (b.finding_id,) and b.conflicts_with == (a.finding_id,)


def test_classifier_vs_classifier_disagreement_is_reported_not_resolved():
    r = agg.aggregate(
        predictions=[
            ep("e1", "urgency", model="tfidf_logreg"),
            ep("e1", "scarcity", model="tfidf_linear_svm", score_type="margin_softmax"),
        ]
    )
    assert len(r.findings) == 2 and not r.superseded
    assert all(f.conflicts_with for f in r.findings)
    assert any("conflict" in w for w in r.coverage_warnings)


def test_duplicate_rule_ids_in_report_rejected():
    rr = rules(**GIFT)
    dup = rr.model_copy(update={"results": rr.results + (rr.results[0],)})
    with pytest.raises(AggregationInputError, match="duplicate rule ids"):
        agg.aggregate(rule_report=dup)


# ---------------------------------------------------------------- missing inputs
def test_no_inputs():
    r = agg.aggregate()
    assert r.outcome == "no_inputs" and not r.findings
    assert not r.inputs.classifier_provided and not r.inputs.rules_provided
    assert r.classifier_summary is None and r.rule_outcomes == ()
    assert any("not evidence" in w for w in r.coverage_warnings)


def test_classifier_only_warns_rules_not_assessed():
    r = agg.aggregate(predictions=[ep("e1", "urgency")])
    assert r.outcome == "findings_reported"
    assert any("No rule report" in w for w in r.coverage_warnings)


def test_rules_only_warns_classifier_not_assessed():
    r = agg.aggregate(rule_report=rules(**GIFT))
    assert any("No classifier predictions" in w for w in r.coverage_warnings)


# ---------------------------------------------------------------- empty / insufficient
def test_all_rules_insufficient_is_not_reported_as_clean():
    r = agg.aggregate(predictions=[], rule_report=rules())
    assert r.outcome == "no_findings_reported" and not r.findings
    assert r.interpretation_notice == INTERPRETATION_NOTICE
    assert all(o.status == "insufficient_signals" for o in r.rule_outcomes)
    text = " ".join(r.coverage_warnings)
    assert "5 rule(s) returned insufficient_signals" in text
    assert "zero elements" in text
    assert "not evidence that the page is safe or compliant" in text


def test_benign_predictions_are_counted_but_never_findings():
    r = agg.aggregate(predictions=[ep("e1", "none"), ep("e2", "none")], rule_report=rules(**GIFT))
    assert r.classifier_summary.benign == 2
    assert [f.category for f in r.findings] == ["basket_sneaking"]


def test_all_benign_gives_no_findings_with_notice():
    r = agg.aggregate(predictions=[ep("e1", "none")])
    assert r.outcome == "no_findings_reported"
    assert "does not mean the page is safe, compliant" in r.interpretation_notice


# ---------------------------------------------------------------- score handling
def test_scores_preserved_exactly_and_never_marked_calibrated():
    r = agg.aggregate(
        predictions=[
            ep("e1", "urgency", score=0.4321, score_type="probability"),
            ep("e2", "scarcity", score=0.5123, score_type="margin_softmax", model="tfidf_linear_svm"),
        ]
    )
    by = {f.subject_id: f for f in r.findings}
    lr, svm = by["e1"].sources[0], by["e2"].sources[0]
    assert (lr.score, lr.score_type) == (0.4321, "probability")
    assert (svm.score, svm.score_type) == (0.5123, "margin_softmax")
    assert lr.calibrated is False and svm.calibrated is False
    assert "NOT a calibrated probability" in svm.score_note
    assert "calibration has not been assessed" in lr.score_note
    assert all(f.calibrated_confidence is None for f in r.findings)


def test_findings_are_not_ordered_by_score():
    r = agg.aggregate(predictions=[ep("b", "urgency", score=0.99), ep("a", "urgency", score=0.11)])
    assert [f.subject_id for f in r.findings] == ["a", "b"]


def test_threshold_is_per_score_type_and_inclusive():
    cfg = AggregationConfig(min_score_by_type={"margin_softmax": 0.6})
    r = Aggregator(cfg).aggregate(
        predictions=[
            ep("keep_eq", "urgency", score=0.6, score_type="margin_softmax", model="svm"),
            ep("drop", "urgency", score=0.5999, score_type="margin_softmax", model="svm"),
            ep("lr_low", "urgency", score=0.2, score_type="probability"),  # no threshold for this type
        ]
    )
    assert sorted(f.subject_id for f in r.findings) == ["keep_eq", "lr_low"]
    s = r.suppressed_predictions[0]
    assert (s.element_id, s.threshold, s.score) == ("drop", 0.6, 0.5999)
    assert r.classifier_summary.suppressed == 1
    assert any("suppressed" in w for w in r.coverage_warnings)


def test_default_config_suppresses_nothing_and_is_marked_provisional():
    r = agg.aggregate(predictions=[ep("e1", "urgency", score=0.01)])
    assert len(r.findings) == 1 and not r.suppressed_predictions
    assert "provisional" in r.config_status
    assert r.config["min_score_by_type"] == {}


def test_threshold_validation():
    with pytest.raises(ValidationError):
        AggregationConfig(min_score_by_type={"probability": 1.5})


# ---------------------------------------------------------------- input validation
def test_invalid_element_prediction_rejected():
    with pytest.raises(AggregationInputError):
        ElementPrediction("", pred("urgency"))
    with pytest.raises(AggregationInputError):
        ElementPrediction("e", "urgency")  # type: ignore[arg-type]
    bad = Prediction(label="urgency", score=1.5, scores={"urgency": 1.5}, score_type="probability", model_name="m")
    with pytest.raises(AggregationInputError):
        ElementPrediction("e", bad)
    nolabel = Prediction(label="urgency", score=0.5, scores={"none": 0.5}, score_type="probability", model_name="m")
    with pytest.raises(AggregationInputError):
        ElementPrediction("e", nolabel)


def test_long_text_is_truncated_in_evidence():
    r = agg.aggregate(predictions=[ep("e1", "urgency", text="x" * 1000)])
    assert len(r.findings[0].sources[0].evidence[0].signals["text"]) == 300


# ---------------------------------------------------------------- determinism / safety
def test_repeatable_and_order_independent():
    preds = [ep("b", "urgency"), ep("a", "scarcity"), ep("gift", "urgency")]
    rr = rules(**GIFT)
    first = agg.aggregate(predictions=preds, rule_report=rr)
    again = agg.aggregate(predictions=preds, rule_report=rr)
    reordered = agg.aggregate(predictions=list(reversed(preds)), rule_report=rr)
    assert first == again == reordered
    assert first.model_dump_json() == reordered.model_dump_json()
    json.loads(first.model_dump_json())


def test_inputs_not_mutated():
    preds = [ep("e1", "urgency")]
    rr = rules(**GIFT)
    before = (rr.model_dump_json(), list(preds))
    agg.aggregate(predictions=preds, rule_report=rr)
    assert (rr.model_dump_json(), preds) == before


def test_no_legal_conclusions_in_output():
    r = agg.aggregate(predictions=[ep("gift", "urgency")], rule_report=rules(**GIFT))
    blob = r.model_dump_json().lower()
    for banned in ("illegal", "unlawful", "violates", "is non-compliant", "guilty"):
        assert banned not in blob
    for f in (*r.findings, *r.superseded):
        if f.ccpa_reference:
            assert f.ccpa_reference.verified_against_official_text is False


# ---------------------------------------------------------------- integration with the real components
@pytest.mark.parametrize("model_key", ["logreg", "linear_svm"])
def test_integration_with_trained_baselines_and_rule_engine(model_key, smoke_dataset_path):
    clf, _ = train_model(model_key, smoke_dataset_path)  # illustrative data: wiring check only
    eps = classify_elements(clf, [("t1", "Only 2 left in stock"), ("t2", "Add to cart")])
    assert [e.element_id for e in eps] == ["t1", "t2"]
    r = agg.aggregate(predictions=eps, rule_report=rules(**GIFT))
    expected_type = "probability" if model_key == "logreg" else "margin_softmax"
    clf_sources = [s for f in (*r.findings, *r.superseded) for s in f.sources if s.source_type == "classifier"]
    assert clf_sources and all(s.score_type == expected_type and not s.calibrated for s in clf_sources)
    assert any(f.category == "basket_sneaking" for f in r.findings)
    assert r.classifier_summary.models == (clf.name,)


def test_classify_elements_empty():
    clf, _ = train_model("logreg", __import__("pathlib").Path(__file__).resolve().parents[2] / "data/smoke_test/illustrative_smoke_test.csv")
    assert classify_elements(clf, []) == []
