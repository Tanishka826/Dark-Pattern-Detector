from abc import ABC, abstractmethod
from typing import Any, ClassVar, Iterable

from app.rules.config import RuleConfig
from app.rules.models import PageSignals
from app.rules.results import Evidence, RuleResult
from app.rules.taxonomy import CCPA_REFERENCES, RuleCategory, RuleStatus


class Rule(ABC):
    """A deterministic check over explicit structured signals. Rules never call the ML classifier."""

    rule_id: ClassVar[str]
    category: ClassVar[RuleCategory]
    title: ClassVar[str]

    @abstractmethod
    def evaluate(self, signals: PageSignals, config: RuleConfig) -> RuleResult: ...

    def _result(
        self,
        status: RuleStatus,
        explanation: str,
        thresholds: dict[str, Any],
        evidence: Iterable[Evidence] = (),
        missing: Iterable[str] = (),
    ) -> RuleResult:
        return RuleResult(
            rule_id=self.rule_id,
            category=self.category,
            title=self.title,
            status=status,
            explanation=explanation,
            evidence=tuple(evidence),
            missing_signals=tuple(missing),
            thresholds=thresholds,
            ccpa_reference=CCPA_REFERENCES[self.category],
        )

    def _insufficient(self, why: str, thresholds: dict[str, Any], missing: Iterable[str]) -> RuleResult:
        return self._result(
            RuleStatus.INSUFFICIENT_SIGNALS,
            f"{why} This is not evidence for or against the pattern.",
            thresholds,
            missing=missing,
        )
