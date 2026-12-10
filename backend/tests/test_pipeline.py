import copy
import json
import math
from pathlib import Path

import pytest

from app.ml.baselines import create_classifier
from app.ml.interface import Prediction, TextClassifier
from app.ml.training import train_model
from app.pipeline import (
    EXPERIMENTAL_LABEL,
    ExperimentalClassifier,
    PipelineConfigError,
    analyze_extraction,
)
from app.signals import ExtractionError, PairHint, map_extraction
from app.signals import cli as signals_cli

SAMPLE_PATH = Path(__file__).parent / "fixtures" / "extraction_sample.json"
PAIR = PairHint(pair_id="popup", accept_element_id="e29", decline_element_id="e30")


@pytest.fixture
def sample():
    return json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def logreg(smoke_dataset_path):
    return train_model("logreg", smoke_dataset_path)[0]  # illustrative data: wiring checks only


@pytest.fixture(scope="module")
def svm(smoke_dataset_path):
    return train_model("linear_svm", smoke_dataset_path)[0]


def el(payload, eid):
    return next(e for e in payload["elements"] if e["id"] == eid)


def all_sources(report):
    findings = [rf.finding for rf in report.findings] + list(report.aggregated.findings) + list(report.aggregated.superseded)
    return [s for f in findings for s in f.sources]


# ============================================================================ defaults and conclusions
def test_classifier_is_off_by_default_and_nothing_classifier_derived_is_reported(sample):
    r = analyze_extraction(sample, [PAIR])
    assert r.classifier_enabled is False and r.experimental is None
    assert all(s.source_type == "rule" for s in all_sources(r))
    assert any("No classifier predictions were provided" in w for w in r.coverage_warnings)


def test_rule_conclusion_counts_without_designated_pairs(sample):
    r = analyze_extraction(sample)
    c = r.rules
    assert (c.total, c.assessed, c.inconclusive, c.triggered, c.not_triggered) == (5, 0, 5, 0, 0)
    assert c.assessment == "none" and "0 of 5" in c.summary and "nothing can be said" in c.summary
    assert all(not s.assessed and s.status == "insufficient_signals" for s in c.per_rule)
    assert r.outcome == "no_findings_reported" and r.findings == ()
    assert "not evidence that the page is safe or compliant" in " ".join(r.coverage_warnings)


def test_rule_conclusion_counts_with_a_designated_pair(sample):
    r = analyze_extraction(sample, [PAIR])
    c = r.rules
    assert (c.total, c.assessed, c.inconclusive, c.triggered, c.not_triggered) == (5, 1, 4, 1, 0)
    assert c.assessment == "partial" and "1 of 5" in c.summary
    ii = next(s for s in c.per_rule if s.rule_id == "II-001")
    assert ii.assessed and ii.status == "triggered" and ii.evidence_count == 1 and ii.evidence_subjects == ("popup",)
    assert r.outcome == "findings_reported"
    assert any("inconclusive: 4" in w for w in r.coverage_warnings)


def test_not_triggered_counts_as_assessed(sample):
    for e in sample["elements"]:
        if e["kind"] == "checkbox" and e["tag"] == "input":
            e["state"].update(checked=False, preselected=False, changed_since_load=False)
    sample["elements"] = [e for e in sample["elements"] if not (e["kind"] == "checkbox" and e["tag"] != "input")]
    r = analyze_extraction(sample)
    bs1 = next(s for s in r.rules.per_rule if s.rule_id == "BS-001")
    assert bs1.status == "not_triggered" and bs1.assessed
    assert r.rules.assessed == 1 and r.rules.not_triggered == 1 and r.rules.assessment == "partial"


# ============================================================================ preservation
def test_source_fields_and_mapping_warnings_are_preserved(sample):
    r = analyze_extraction(sample, [PAIR])
    m = map_extraction(sample, [PAIR])
    assert r.source == m.source and r.fields == m.fields and r.mapping_warnings == m.warnings
    assert {f.field: f.status for f in r.fields} == {
        "options": "mapped", "cart_lines": "not_available", "control_pairs": "mapped",
        "price_observations": "not_available", "prompt_events": "not_available",
    }
    assert r.source.page_url.endswith("sample_checkout.html") and r.source.element_count == 30
    assert set(m.warnings) <= set(r.coverage_warnings)


def test_truncation_is_carried_into_the_report_and_qualifies_not_triggered(sample):
    for e in sample["elements"]:
        if e["kind"] == "checkbox" and e["tag"] == "input":
            e["state"].update(checked=False, preselected=False, changed_since_load=False)
    sample["elements"] = [e for e in sample["elements"] if not (e["kind"] == "checkbox" and e["tag"] != "input")]
    sample["stats"]["truncated"] = True
    r = analyze_extraction(sample)
    assert r.source.extraction_truncated is True
    assert next(s for s in r.rules.per_rule if s.rule_id == "BS-001").status == "not_triggered"
    text = " ".join(r.coverage_warnings)
    assert "truncated by a limit" in text  # the mapper's own warning
    assert "'not_triggered' results apply only to the elements that were extracted" in text
    assert any(f.field == "options" and f.status == "mapped" for f in r.fields)


def test_missing_signal_paths_resolve_to_element_ids(sample):
    r = analyze_extraction(sample)
    bs1 = next(s for s in r.rules.per_rule if s.rule_id == "BS-001")
    assert {m.refers_to for m in bs1.missing} == {"e2", "e6", "e8", "e14"}
    assert all(m.path.startswith("options[") for m in bs1.missing)
    bs2 = next(s for s in r.rules.per_rule if s.rule_id == "BS-002")
    assert [m.refers_to for m in bs2.missing] == [None]  # a signal that is not a page element


def test_findings_carry_resolved_element_ids(sample):
    r = analyze_extraction(sample, [PAIR, PairHint(pair_id="page", accept_element_id="e15", decline_element_id="e16")])
    by_subject = {rf.finding.subject_id: rf for rf in r.findings}
    assert by_subject["popup"].element_ids == ("e29", "e30")
    assert by_subject["page"].element_ids == ("e15", "e16")
    ids = {e["id"] for e in sample["elements"]}
    assert all(set(rf.element_ids) <= ids for rf in r.findings)


# ============================================================================ robustness
def test_invalid_inputs_raise_clear_errors(sample):
    with pytest.raises(ExtractionError):
        analyze_extraction({"schema_version": "9.9.9"})
    with pytest.raises(ExtractionError):
        analyze_extraction("nope")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="not in this extraction"):
        analyze_extraction(sample, [PairHint(pair_id="p", accept_element_id="e15", decline_element_id="e404")])


def test_empty_extraction_is_never_reported_as_clean(sample):
    sample["elements"] = []
    r = analyze_extraction(sample)
    assert r.rules.assessment == "none" and r.outcome == "no_findings_reported"
    assert "nothing can be said about this page" in r.rules.summary
    assert "not evidence that the page is safe or compliant" in " ".join(r.coverage_warnings)


def test_deterministic_serialisable_and_non_mutating(sample):
    before = copy.deepcopy(sample)
    a, b = analyze_extraction(sample, [PAIR]), analyze_extraction(sample, [PAIR])
    assert a == b and a.model_dump_json() == b.model_dump_json()
    assert json.loads(a.model_dump_json())["rules"]["total"] == 5
    assert sample == before


def test_pipeline_has_no_network_code():
    text = (Path(__file__).parents[1] / "app" / "pipeline.py").read_text(encoding="utf-8")
    for banned in ("import socket", "import urllib", "import requests", "import httpx", "http.client", "import aiohttp"):
        assert banned not in text


# ============================================================================ experimental classifier
def test_experimental_config_requires_explicit_valid_thresholds(logreg):
    with pytest.raises(PipelineConfigError, match="thresholds are required"):
        ExperimentalClassifier(logreg, {})
    for bad in (1.5, -0.1, math.nan, math.inf, True, "0.5"):
        with pytest.raises(PipelineConfigError):
            ExperimentalClassifier(logreg, {"probability": bad})  # type: ignore[dict-item]
    with pytest.raises(PipelineConfigError, match="non-empty"):
        ExperimentalClassifier(logreg, {"": 0.5})
    with pytest.raises(PipelineConfigError, match="fitted"):
        ExperimentalClassifier(create_classifier("logreg"), {"probability": 0.5})
    with pytest.raises(PipelineConfigError, match="TextClassifier"):
        ExperimentalClassifier(object(), {"probability": 0.5})  # type: ignore[arg-type]


def test_experimental_threshold_must_cover_the_models_score_type(sample, logreg, svm):
    with pytest.raises(PipelineConfigError, match="probability"):
        analyze_extraction(sample, experimental_classifier=ExperimentalClassifier(logreg, {"margin_softmax": 0.5}))
    with pytest.raises(PipelineConfigError, match="margin_softmax"):
        analyze_extraction(sample, experimental_classifier=ExperimentalClassifier(svm, {"probability": 0.5}))


def test_experimental_output_is_labelled_and_kept_out_of_findings(sample, logreg):
    exp = ExperimentalClassifier(logreg, {"probability": 0.0})
    r = analyze_extraction(sample, [PAIR], experimental_classifier=exp)
    assert r.classifier_enabled is True and r.experimental is not None
    e = r.experimental
    assert e.label == EXPERIMENTAL_LABEL and e.label.startswith("EXPERIMENTAL") and "No accuracy has been established" in e.label
    assert e.models == (logreg.name,) and e.min_score_by_type == {"probability": 0.0}
    assert e.findings, "threshold 0.0 should let the smoke model's predictions through for the experiment"
    assert all(rf.experimental for rf in e.findings)
    assert all(any(s.source_type == "classifier" for s in rf.finding.sources) for rf in e.findings)
    # genuine findings never contain classifier output
    assert all(s.source_type == "rule" for s in all_sources(r))
    assert all(not rf.experimental for rf in r.findings)
    ids = {x["id"] for x in sample["elements"]}
    assert all(set(rf.element_ids) <= ids for rf in e.findings)
    assert all(rf.finding.subject_id in ids for rf in e.findings if rf.finding.subject_kind == "element")
    text = " ".join(r.coverage_warnings)
    assert "experimental" in text and "No classifier predictions were provided" not in text


def test_enabling_the_experiment_does_not_change_rule_results(sample, logreg):
    off = analyze_extraction(sample, [PAIR])
    on = analyze_extraction(sample, [PAIR], experimental_classifier=ExperimentalClassifier(logreg, {"probability": 0.0}))
    assert on.rules == off.rules and on.findings == off.findings and on.outcome == off.outcome
    assert on.aggregated == off.aggregated and on.fields == off.fields


def test_experimental_thresholds_suppress_and_record_predictions(sample, logreg):
    r = analyze_extraction(sample, experimental_classifier=ExperimentalClassifier(logreg, {"probability": 1.0}))
    assert r.experimental.findings == () and r.experimental.suppressed_predictions
    assert r.experimental.classifier_summary.suppressed == len(r.experimental.suppressed_predictions)
    assert r.findings == () and r.outcome == "no_findings_reported"  # still nothing genuine reported


def test_experimental_svm_scores_stay_marked_uncalibrated(sample, svm):
    r = analyze_extraction(sample, experimental_classifier=ExperimentalClassifier(svm, {"margin_softmax": 0.0}))
    sources = [s for rf in r.experimental.findings for s in rf.finding.sources if s.source_type == "classifier"]
    assert sources and all(s.score_type == "margin_softmax" and s.calibrated is False for s in sources)
    assert all("NOT a calibrated probability" in s.score_note for s in sources)


def test_experimental_with_no_text_elements_is_well_formed(sample, logreg):
    sample["elements"] = []
    r = analyze_extraction(sample, experimental_classifier=ExperimentalClassifier(logreg, {"probability": 0.5}))
    assert r.experimental.findings == () and r.experimental.classifier_summary.predictions_received == 0


class _StubClassifier(TextClassifier):
    """Fitted stub emitting an unrecognised score type, to prove thresholds are enforced per score type."""

    name = "stub"
    labels = ["none", "urgency"]
    is_fitted = True

    def fit(self, texts, labels):
        return self

    def predict(self, texts):
        return [Prediction("urgency", 0.9, {"none": 0.1, "urgency": 0.9}, "stub_score", "stub") for _ in texts]


def test_unrecognised_score_types_need_their_own_threshold(sample):
    with pytest.raises(PipelineConfigError, match="stub_score"):
        analyze_extraction(sample, experimental_classifier=ExperimentalClassifier(_StubClassifier(), {"probability": 0.5}))
    r = analyze_extraction(sample, experimental_classifier=ExperimentalClassifier(_StubClassifier(), {"stub_score": 0.5}))
    assert r.experimental.findings and all(rf.experimental for rf in r.experimental.findings)


# ============================================================================ CLI on the pipeline
def test_cli_reports_assessed_versus_inconclusive_rules(capsys, tmp_path):
    pairs = tmp_path / "pairs.json"
    pairs.write_text(json.dumps([PAIR.model_dump()]), encoding="utf-8")
    assert signals_cli.main([str(SAMPLE_PATH), "--pairs", str(pairs)]) == 0
    captured = capsys.readouterr()
    assert "1 of 5" in captured.err and "inconclusive: 4" in captured.err
    out = json.loads(captured.out)
    s = out["summary"]
    assert (s["rules_total"], s["rules_assessed"], s["rules_inconclusive"], s["rules_triggered"]) == (5, 1, 4, 1)
    assert s["assessment"] == "partial" and out["classifier_enabled"] is False
    assert out["findings"] == [
        {"finding_id": out["findings"][0]["finding_id"], "category": "interface_interference", "subject_kind": "control_pair",
         "subject_id": "popup", "element_ids": ["e29", "e30"], "sources": ["II-001"]}
    ]
    assert all("assessed" in r for r in out["rules"])
    assert any("inconclusive" in w for w in out["warnings"])


def test_cli_none_assessed_is_stated_plainly(capsys):
    assert signals_cli.main([str(SAMPLE_PATH)]) == 0
    captured = capsys.readouterr()
    assert "0 of 5" in captured.err and "nothing can be said about this page" in captured.err
    out = json.loads(captured.out)
    assert out["summary"]["assessment"] == "none" and out["findings"] == []
    assert any("not evidence that the page is safe or compliant" in w for w in out["warnings"])


def test_cli_full_flag_prints_the_complete_report(capsys):
    assert signals_cli.main([str(SAMPLE_PATH), "--full"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["pipeline_version"] and out["aggregated"]["outcome"] == "no_findings_reported"
    assert out["rules"]["total"] == 5 and out["experimental"] is None


def test_cli_never_enables_the_classifier():
    import inspect

    src = inspect.getsource(signals_cli)
    assert "experimental_classifier" not in src and "ExperimentalClassifier" not in src and "load_model" not in src
