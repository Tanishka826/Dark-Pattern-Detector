"""Local analysis pipeline: extension JSON -> signal mapping -> rule engine -> aggregation.

Offline and pure: no HTTP, no files, no persistence. The text classifier is OFF by default. When it is enabled
for an experiment its output is kept in a separate, labelled `experimental` section and never appears among
`findings`, so a model that has not been validated can not be mistaken for a genuine result.
"""
import math
from dataclasses import dataclass
from typing import Literal, Mapping

from pydantic import BaseModel, ConfigDict

from app.aggregation import Aggregator, AggregationConfig, classify_elements
from app.aggregation.models import AggregatedReport, ClassifierSummary, Finding, SuppressedPrediction
from app.ml.interface import TextClassifier
from app.rules import RuleEngine, RuleStatus
from app.rules.results import RuleReport
from app.signals import MappingConfig, PairHint, classifier_inputs, map_extraction, parse_extraction
from app.signals.extraction import ExtractionResult
from app.signals.mapping import FieldMapping, MappingResult, SourceRef

PIPELINE_VERSION = "0.1.0"

EXPERIMENTAL_LABEL = (
    "EXPERIMENTAL: unvalidated model output. It is not a finding and not evidence that any pattern is present. "
    "No accuracy has been established for this model."
)


class PipelineConfigError(ValueError):
    """The pipeline was configured unsafely or inconsistently (e.g. experimental classifier without thresholds)."""


@dataclass(frozen=True)
class ExperimentalClassifier:
    """Opt-in for classifier experiments. Requires explicit score thresholds (per score type) and a fitted model."""

    classifier: TextClassifier
    min_score_by_type: Mapping[str, float]

    def __post_init__(self) -> None:
        if not isinstance(self.classifier, TextClassifier):
            raise PipelineConfigError("classifier must implement TextClassifier")
        if not self.classifier.is_fitted:
            raise PipelineConfigError("the experimental classifier must be fitted")
        if not self.min_score_by_type:
            raise PipelineConfigError("explicit min_score_by_type thresholds are required for the experimental classifier")
        for score_type, threshold in self.min_score_by_type.items():
            if not isinstance(score_type, str) or not score_type:
                raise PipelineConfigError("threshold keys must be non-empty score type names")
            if isinstance(threshold, bool) or not isinstance(threshold, (int, float)) or not math.isfinite(threshold):
                raise PipelineConfigError(f"threshold for {score_type!r} must be a finite number")
            if not 0.0 <= threshold <= 1.0:
                raise PipelineConfigError(f"threshold for {score_type!r} must be within [0, 1], got {threshold}")


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True)


class MissingRef(_Frozen):
    path: str  # rule signal path, e.g. "options[2].cost_amount"
    refers_to: str | None  # extension element id (or pair id) the path points at, when it points at one


class RuleSummary(_Frozen):
    rule_id: str
    category: str
    title: str
    status: str
    assessed: bool  # reached a conclusion (triggered or not_triggered) on the supplied signals
    evidence_count: int
    evidence_subjects: tuple[str | None, ...] = ()  # subject ids of the evidence (element, pair, ...)
    missing: tuple[MissingRef, ...] = ()


class RuleConclusions(_Frozen):
    total: int
    assessed: int
    inconclusive: int
    triggered: int
    not_triggered: int
    assessment: Literal["none", "partial", "all"]
    summary: str
    per_rule: tuple[RuleSummary, ...]


class ResolvedFinding(_Frozen):
    finding: Finding
    element_ids: tuple[str, ...]  # page elements behind the finding's subject (empty if it is not a page element)
    experimental: bool = False


class ExperimentalSection(_Frozen):
    label: str = EXPERIMENTAL_LABEL
    models: tuple[str, ...]
    min_score_by_type: dict[str, float]
    findings: tuple[ResolvedFinding, ...]
    superseded: tuple[ResolvedFinding, ...]
    suppressed_predictions: tuple[SuppressedPrediction, ...]
    classifier_summary: ClassifierSummary | None


class AnalysisReport(_Frozen):
    pipeline_version: str = PIPELINE_VERSION
    source: SourceRef
    fields: tuple[FieldMapping, ...]
    mapping_warnings: tuple[str, ...]
    rules: RuleConclusions
    outcome: Literal["findings_reported", "no_findings_reported"]
    findings: tuple[ResolvedFinding, ...]  # rule-derived only; never classifier output
    classifier_enabled: bool
    experimental: ExperimentalSection | None
    coverage_warnings: tuple[str, ...]
    interpretation_notice: str
    aggregated: AggregatedReport  # full rule-only aggregation, kept for audit


def _conclusions(rule_report: RuleReport, mapping: MappingResult) -> RuleConclusions:
    per_rule = []
    for r in rule_report.results:
        assessed = r.status in (RuleStatus.TRIGGERED, RuleStatus.NOT_TRIGGERED)
        per_rule.append(
            RuleSummary(
                rule_id=r.rule_id,
                category=r.category.value,
                title=r.title,
                status=r.status.value,
                assessed=assessed,
                evidence_count=len(r.evidence),
                evidence_subjects=tuple(e.element_id for e in r.evidence),
                missing=tuple(MissingRef(path=p, refers_to=mapping.resolve_signal_path(p)) for p in r.missing_signals),
            )
        )
    total = len(per_rule)
    triggered = sum(1 for s in per_rule if s.status == RuleStatus.TRIGGERED.value)
    not_triggered = sum(1 for s in per_rule if s.status == RuleStatus.NOT_TRIGGERED.value)
    assessed = triggered + not_triggered
    inconclusive = total - assessed
    summary = (
        f"Rules that reached a conclusion on the supplied signals: {assessed} of {total} "
        f"({triggered} triggered, {not_triggered} not triggered); inconclusive: {inconclusive}."
    )
    if assessed == 0:
        summary += " No rule could reach a conclusion, so nothing can be said about this page from these signals."
    return RuleConclusions(
        total=total,
        assessed=assessed,
        inconclusive=inconclusive,
        triggered=triggered,
        not_triggered=not_triggered,
        assessment="none" if assessed == 0 else "all" if inconclusive == 0 else "partial",
        summary=summary,
        per_rule=tuple(per_rule),
    )


def _resolve(findings: tuple[Finding, ...], mapping: MappingResult, experimental: bool = False) -> tuple[ResolvedFinding, ...]:
    return tuple(
        ResolvedFinding(
            finding=f,
            element_ids=mapping.element_ids_for(f.subject_kind, f.subject_id),
            experimental=experimental,
        )
        for f in findings
    )


def _experimental_section(
    exp: ExperimentalClassifier, extraction: ExtractionResult, rule_report: RuleReport, mapping: MappingResult
) -> ExperimentalSection:
    predictions = classify_elements(exp.classifier, classifier_inputs(extraction))
    uncovered = sorted({p.prediction.score_type for p in predictions} - set(exp.min_score_by_type))
    if uncovered:
        raise PipelineConfigError(f"no threshold configured for score type(s): {', '.join(uncovered)}")
    full = Aggregator(AggregationConfig(min_score_by_type=dict(exp.min_score_by_type))).aggregate(
        predictions=predictions, rule_report=rule_report
    )
    has_classifier = lambda f: any(s.source_type == "classifier" for s in f.sources)  # noqa: E731
    return ExperimentalSection(
        models=full.classifier_summary.models if full.classifier_summary else (),
        min_score_by_type=dict(exp.min_score_by_type),
        findings=_resolve(tuple(f for f in full.findings if has_classifier(f)), mapping, experimental=True),
        superseded=_resolve(full.superseded, mapping, experimental=True),
        suppressed_predictions=full.suppressed_predictions,
        classifier_summary=full.classifier_summary,
    )


def _warnings(mapping: MappingResult, rules: RuleConclusions, base: AggregatedReport, experimental: bool) -> tuple[str, ...]:
    out: list[str] = list(mapping.warnings)
    if mapping.source.extraction_truncated:
        out.append(
            "The extraction was truncated: 'not_triggered' results apply only to the elements that were extracted, "
            "not to the whole page."
        )
    if rules.inconclusive:
        out.append(rules.summary)
    for w in base.coverage_warnings:
        if "returned insufficient_signals" in w:
            continue  # already stated, with counts, by the rules summary
        if experimental and w.startswith("No classifier predictions were provided"):
            continue
        out.append(w)
    if experimental:
        out.append(
            "Text classifier output is experimental and listed separately under `experimental`; "
            "text-based patterns have not been assessed by any validated model."
        )
    return tuple(dict.fromkeys(out))


def analyze_extraction(
    payload: dict | ExtractionResult,
    pair_hints: list[PairHint] | None = None,
    *,
    mapping_config: MappingConfig | None = None,
    experimental_classifier: ExperimentalClassifier | None = None,
) -> AnalysisReport:
    """Run the full local pipeline on one extension extraction.

    Raises ExtractionError for a malformed payload, ValueError for invalid pair designations, and
    PipelineConfigError for an unsafe experimental-classifier configuration.
    """
    extraction = parse_extraction(payload)
    mapping = map_extraction(extraction, pair_hints, mapping_config)
    rule_report = RuleEngine().evaluate(mapping.signals)
    rules = _conclusions(rule_report, mapping)
    base = Aggregator().aggregate(rule_report=rule_report)  # rules only: the genuine findings
    experimental = (
        _experimental_section(experimental_classifier, extraction, rule_report, mapping) if experimental_classifier else None
    )
    return AnalysisReport(
        source=mapping.source,
        fields=mapping.fields,
        mapping_warnings=mapping.warnings,
        rules=rules,
        outcome=base.outcome if base.outcome != "no_inputs" else "no_findings_reported",
        findings=_resolve(base.findings, mapping),
        classifier_enabled=experimental_classifier is not None,
        experimental=experimental,
        coverage_warnings=_warnings(mapping, rules, base, experimental is not None),
        interpretation_notice=base.interpretation_notice,
        aggregated=base,
    )
