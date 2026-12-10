import hashlib
from dataclasses import dataclass, field
from typing import Sequence

from app.aggregation.adapters import Candidate, adapt_predictions, adapt_rule_report
from app.aggregation.config import AggregationConfig
from app.aggregation.inputs import ElementPrediction
from app.aggregation.models import (
    AggregatedReport,
    ClassifierSummary,
    Finding,
    FindingSource,
    InputStatus,
)
from app.rules.results import RuleReport
from app.rules.taxonomy import CCPA_REFERENCES

_CCPA_BY_CATEGORY = {c.value: ref for c, ref in CCPA_REFERENCES.items()}
_ORIGIN_PRIORITY = {"rule_engine": 0, "configured_mapping": 1, "classifier_label": 2}
_SUPERSEDE_REASON = (
    "Synopsis 9.6 conflict policy: for the same element the structural rule result is preferred over a "
    "classifier result of a different category. The classifier finding is retained here for audit."
)


@dataclass
class _Draft:
    kind: str
    sid: str | None
    category: str
    origin: str
    sources: list[FindingSource] = field(default_factory=list)
    conflicts_with: set[str] = field(default_factory=set)
    superseded_by: set[str] = field(default_factory=set)

    @property
    def fid(self) -> str:
        return "F-" + hashlib.sha1(f"{self.kind}|{self.sid}|{self.category}".encode()).hexdigest()[:10]

    @property
    def has_rule(self) -> bool:
        return any(s.source_type == "rule" for s in self.sources)

    def add(self, source: FindingSource, origin: str) -> None:
        if _ORIGIN_PRIORITY[origin] < _ORIGIN_PRIORITY[self.origin]:
            self.origin = origin
        for i, existing in enumerate(self.sources):
            if (existing.source_type, existing.source_id) == (source.source_type, source.source_id):
                # Same component reporting the same subject twice: keep one source, combine its evidence.
                self.sources[i] = existing.model_copy(update={"evidence": existing.evidence + source.evidence})
                return
        self.sources.append(source)


class Aggregator:
    """Merges classifier predictions and a rule report into one finding list.

    It never combines or re-scales scores, never produces a calibrated confidence, and never treats an empty
    result as evidence of safety or compliance. Page-level scoring and explanation are separate components.
    """

    def __init__(self, config: AggregationConfig | None = None):
        self.config = config or AggregationConfig()

    def aggregate(
        self,
        *,
        predictions: Sequence[ElementPrediction] | None = None,
        rule_report: RuleReport | None = None,
    ) -> AggregatedReport:
        cfg = self.config
        inputs = InputStatus(classifier_provided=predictions is not None, rules_provided=rule_report is not None)

        candidates: list[Candidate] = []
        rule_outcomes = ()
        if rule_report is not None:
            rule_candidates, outcomes = adapt_rule_report(rule_report)
            candidates += rule_candidates
            rule_outcomes = tuple(outcomes)

        classifier_summary = None
        suppressed = ()
        if predictions is not None:
            adapted = adapt_predictions(list(predictions), cfg)
            candidates += adapted.candidates
            suppressed = tuple(adapted.suppressed)
            classifier_summary = ClassifierSummary(
                models=adapted.models,
                predictions_received=len(predictions),
                benign=adapted.benign,
                suppressed=len(adapted.suppressed),
                reported=len(adapted.candidates),
            )

        drafts = self._merge(candidates)
        self._resolve_conflicts(drafts)
        reported, superseded = self._finalise(drafts)

        if not (inputs.classifier_provided or inputs.rules_provided):
            outcome = "no_inputs"
        elif reported:
            outcome = "findings_reported"
        else:
            outcome = "no_findings_reported"

        return AggregatedReport(
            outcome=outcome,
            inputs=inputs,
            findings=reported,
            superseded=superseded,
            suppressed_predictions=suppressed,
            rule_outcomes=rule_outcomes,
            classifier_summary=classifier_summary,
            coverage_warnings=self._warnings(inputs, rule_outcomes, classifier_summary, reported, superseded),
            config=cfg.model_dump(mode="json"),
        )

    @staticmethod
    def _merge(candidates: list[Candidate]) -> dict[tuple, _Draft]:
        # A defensible match is the same subject (same kind AND id) with the same category. Nothing else merges.
        drafts: dict[tuple, _Draft] = {}
        for c in candidates:
            key = (c.subject_kind, c.subject_id, c.category)
            draft = drafts.setdefault(key, _Draft(c.subject_kind, c.subject_id, c.category, c.origin))
            draft.add(c.source, c.origin)
        return drafts

    def _resolve_conflicts(self, drafts: dict[tuple, _Draft]) -> None:
        groups: dict[tuple, list[_Draft]] = {}
        for d in drafts.values():
            if d.sid is not None:
                groups.setdefault((d.kind, d.sid), []).append(d)

        for group in groups.values():
            rule_side = [d for d in group if d.has_rule]
            clf_side = [d for d in group if not d.has_rule]
            if rule_side and clf_side:
                for c in clf_side:
                    if self.config.conflict_policy == "prefer_rules":
                        c.superseded_by |= {r.fid for r in rule_side}
                    else:
                        c.conflicts_with |= {r.fid for r in rule_side}
                        for r in rule_side:
                            r.conflicts_with.add(c.fid)
            # Different categories from classifiers alone are a genuine disagreement. Two different rules on one
            # element can both hold, so rule-vs-rule is not treated as a conflict.
            live_clf = [c for c in clf_side if not c.superseded_by]
            for a in live_clf:
                a.conflicts_with |= {b.fid for b in live_clf if b is not a}

    def _finalise(self, drafts: dict[tuple, _Draft]) -> tuple[tuple[Finding, ...], tuple[Finding, ...]]:
        reported, superseded = [], []
        for d in sorted(drafts.values(), key=lambda x: (x.kind, x.sid or "", x.category)):
            sources = tuple(sorted(d.sources, key=lambda s: (s.source_type != "rule", s.source_id)))
            notes = []
            if d.has_rule:
                notes.append("Potential signal from structured inputs; not a legal determination.")
            if any(s.source_type == "classifier" for s in sources):
                notes.append("Classifier scores are uncalibrated and are not combined with any other source.")
            if len(sources) > 1:
                notes.append("Reported by multiple sources; their scores are kept separate and are not merged.")
            if d.conflicts_with:
                notes.append("Other components assigned a different category to the same element.")
            if d.superseded_by:
                notes.append(_SUPERSEDE_REASON)
            ref = _CCPA_BY_CATEGORY.get(d.category)
            f = Finding(
                finding_id=d.fid,
                subject_kind=d.kind,
                subject_id=d.sid,
                category=d.category,
                category_origin=d.origin,
                status="superseded" if d.superseded_by else "reported",
                sources=sources,
                agreement="multiple_sources" if len(sources) > 1 else "single_source",
                ccpa_reference=ref,
                conflicts_with=tuple(sorted(d.conflicts_with)),
                superseded_by=tuple(sorted(d.superseded_by)),
                notes=tuple(notes),
            )
            (superseded if d.superseded_by else reported).append(f)
        return tuple(reported), tuple(superseded)

    @staticmethod
    def _warnings(inputs, rule_outcomes, classifier_summary, reported, superseded) -> tuple[str, ...]:
        w: list[str] = []
        if not inputs.classifier_provided:
            w.append("No classifier predictions were provided; text-based patterns were not assessed.")
        elif classifier_summary and classifier_summary.predictions_received == 0:
            w.append("The classifier was provided but received zero elements.")
        if not inputs.rules_provided:
            w.append("No rule report was provided; structural patterns were not assessed.")
        else:
            not_assessed = [r.rule_id for r in rule_outcomes if r.status == "insufficient_signals"]
            if not_assessed:
                w.append(
                    f"{len(not_assessed)} rule(s) returned insufficient_signals and did not run to a conclusion: "
                    f"{', '.join(not_assessed)}."
                )
        if classifier_summary and classifier_summary.suppressed:
            w.append(
                f"{classifier_summary.suppressed} classifier prediction(s) were suppressed by the provisional "
                "score thresholds and are listed separately."
            )
        if superseded:
            w.append(f"{len(superseded)} classifier finding(s) were superseded by a rule finding on the same element.")
        if any(f.conflicts_with for f in reported):
            w.append("Some findings conflict with each other (different categories on the same element).")
        if not reported:
            w.append("No findings were reported. This is not evidence that the page is safe or compliant.")
        return tuple(w)
