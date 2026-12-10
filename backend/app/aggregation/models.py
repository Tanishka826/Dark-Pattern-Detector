"""Unified finding/report structures. Source scores are preserved, never combined or calibrated."""
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.rules.taxonomy import CcpaReference

AGGREGATOR_VERSION = "0.1.0"

INTERPRETATION_NOTICE = (
    "An empty or short list of findings does not mean the page is safe, compliant, or free of dark patterns. "
    "It reflects only what the supplied inputs allowed these components to check. Findings are potential "
    "signals, not legal determinations."
)
CONFIG_STATUS = "provisional: not tuned or validated; see README"

SourceType = Literal["rule", "classifier"]
CategoryOrigin = Literal["rule_engine", "configured_mapping", "classifier_label"]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True)


class SourceEvidence(_Frozen):
    description: str
    signals: dict[str, Any]


class FindingSource(_Frozen):
    """One component's contribution to a finding, kept exactly as emitted."""

    source_type: SourceType
    source_id: str  # rule id (e.g. "BS-001") or classifier model name (e.g. "tfidf_logreg")
    native_label: str  # rule category value, or the classifier's own label
    score: float | None = None  # classifier score as emitted; None for rules
    score_type: str = "none"  # "probability" | "margin_softmax" | "none"
    calibrated: bool = False  # no source in this prototype provides a calibrated confidence
    score_note: str
    all_scores: dict[str, float] | None = None  # full classifier distribution
    evidence: tuple[SourceEvidence, ...] = ()
    thresholds: dict[str, Any] | None = None  # rule thresholds in force
    missing_signals: tuple[str, ...] = ()  # rule signals that were missing (other items)


class Finding(_Frozen):
    finding_id: str  # deterministic hash of (subject_kind, subject_id, category)
    subject_kind: str  # element | cart_line | control_pair | price_component | prompt | page
    subject_id: str | None
    category: str
    category_origin: CategoryOrigin
    status: Literal["reported", "superseded"]
    sources: tuple[FindingSource, ...]
    agreement: Literal["single_source", "multiple_sources"]
    calibrated_confidence: float | None = None  # always None: no calibrated confidence exists yet
    ccpa_reference: CcpaReference | None = None  # category name only; unverified (see reference)
    conflicts_with: tuple[str, ...] = ()
    superseded_by: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()


class SuppressedPrediction(_Frozen):
    element_id: str
    model_name: str
    label: str
    score: float
    score_type: str
    threshold: float
    reason: str


class RuleOutcome(_Frozen):
    rule_id: str
    category: str
    status: str
    missing_signals: tuple[str, ...] = ()


class ClassifierSummary(_Frozen):
    models: tuple[str, ...]
    predictions_received: int
    benign: int
    suppressed: int
    reported: int  # predictions that became (or merged into) a finding candidate


class InputStatus(_Frozen):
    classifier_provided: bool
    rules_provided: bool


class AggregatedReport(_Frozen):
    aggregator_version: str = AGGREGATOR_VERSION
    outcome: Literal["findings_reported", "no_findings_reported", "no_inputs"]
    inputs: InputStatus
    findings: tuple[Finding, ...] = ()
    superseded: tuple[Finding, ...] = ()
    suppressed_predictions: tuple[SuppressedPrediction, ...] = ()
    rule_outcomes: tuple[RuleOutcome, ...] = ()
    classifier_summary: ClassifierSummary | None = None
    coverage_warnings: tuple[str, ...] = ()
    interpretation_notice: str = INTERPRETATION_NOTICE
    config: dict[str, Any] = Field(default_factory=dict)
    config_status: str = CONFIG_STATUS
