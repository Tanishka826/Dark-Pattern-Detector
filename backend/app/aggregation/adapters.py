"""Normalise classifier predictions and rule results into candidate findings."""
from dataclasses import dataclass
from typing import Sequence

from app.aggregation.config import AggregationConfig
from app.aggregation.inputs import AggregationInputError, ElementPrediction, truncate
from app.aggregation.models import CategoryOrigin, FindingSource, RuleOutcome, SourceEvidence, SuppressedPrediction
from app.rules.results import RuleReport
from app.rules.taxonomy import RuleStatus

# What namespace each rule's evidence `element_id` lives in. Only "element" ids are DOM element ids and may be
# matched against classifier element ids; the others identify a pair, cart line, charge or prompt and are never
# matched with a classifier element, even if the strings happen to be equal.
RULE_SUBJECT_KINDS = {
    "BS-001": "element",
    "BS-002": "cart_line",
    "II-001": "control_pair",
    "DP-001": "price_component",
    "NG-001": "prompt",
}
CLASSIFIER_SUBJECT_KIND = "element"

SCORE_NOTES = {
    "probability": "Model-reported class probability; calibration has not been assessed.",
    "margin_softmax": "Softmax over SVM margins: a relative ranking, NOT a calibrated probability.",
}
RULE_SCORE_NOTE = "Rule results carry no score; no confidence value is assigned."


@dataclass(frozen=True)
class Candidate:
    subject_kind: str
    subject_id: str | None
    category: str
    origin: CategoryOrigin
    source: FindingSource


@dataclass(frozen=True)
class ClassifierAdapted:
    candidates: list[Candidate]
    suppressed: list[SuppressedPrediction]
    benign: int
    models: tuple[str, ...]


def adapt_predictions(preds: Sequence[ElementPrediction], cfg: AggregationConfig) -> ClassifierAdapted:
    seen: set[tuple[str, str]] = set()
    for ep in preds:
        key = (ep.element_id, ep.prediction.model_name)
        if key in seen:
            raise AggregationInputError(f"duplicate prediction for element {key[0]!r} from model {key[1]!r}")
        seen.add(key)

    candidates: list[Candidate] = []
    suppressed: list[SuppressedPrediction] = []
    benign = 0
    for ep in preds:
        p = ep.prediction
        if p.label in cfg.benign_labels:
            benign += 1
            continue
        threshold = cfg.min_score_by_type.get(p.score_type)
        if threshold is not None and p.score < threshold:
            suppressed.append(
                SuppressedPrediction(
                    element_id=ep.element_id,
                    model_name=p.model_name,
                    label=p.label,
                    score=p.score,
                    score_type=p.score_type,
                    threshold=threshold,
                    reason=f"{p.score_type} score below the configured (provisional) minimum",
                )
            )
            continue
        category = cfg.label_to_category.get(p.label, p.label)
        origin: CategoryOrigin = "configured_mapping" if category != p.label else "classifier_label"
        source = FindingSource(
            source_type="classifier",
            source_id=p.model_name,
            native_label=p.label,
            score=p.score,
            score_type=p.score_type,
            score_note=SCORE_NOTES.get(p.score_type, "Unrecognised score type; treat as an uncalibrated score."),
            all_scores=dict(p.scores),
            evidence=(
                SourceEvidence(
                    description="Classified from the element's visible text.",
                    signals={"text": truncate(ep.text)},
                ),
            ),
        )
        candidates.append(Candidate(CLASSIFIER_SUBJECT_KIND, ep.element_id, category, origin, source))
    models = tuple(sorted({ep.prediction.model_name for ep in preds}))
    return ClassifierAdapted(candidates, suppressed, benign, models)


def adapt_rule_report(report: RuleReport) -> tuple[list[Candidate], list[RuleOutcome]]:
    ids = [r.rule_id for r in report.results]
    if len(set(ids)) != len(ids):
        raise AggregationInputError(f"rule report contains duplicate rule ids: {ids}")

    candidates: list[Candidate] = []
    outcomes: list[RuleOutcome] = []
    for r in report.results:
        outcomes.append(
            RuleOutcome(
                rule_id=r.rule_id, category=r.category.value, status=r.status.value, missing_signals=r.missing_signals
            )
        )
        if r.status is not RuleStatus.TRIGGERED:
            continue
        kind = RULE_SUBJECT_KINDS.get(r.rule_id, "rule_subject")
        items = r.evidence or ()
        for ev in items:
            candidates.append(_rule_candidate(r, kind, ev.element_id, (SourceEvidence(description=ev.description, signals=ev.signals),)))
        if not items:
            candidates.append(_rule_candidate(r, "page", None, ()))
    return candidates, outcomes


def _rule_candidate(r, kind: str, subject_id: str | None, evidence: tuple[SourceEvidence, ...]) -> Candidate:
    source = FindingSource(
        source_type="rule",
        source_id=r.rule_id,
        native_label=r.category.value,
        score_note=RULE_SCORE_NOTE,
        evidence=evidence,
        thresholds=dict(r.thresholds),
        missing_signals=r.missing_signals,
    )
    return Candidate(kind, subject_id, r.category.value, "rule_engine", source)
